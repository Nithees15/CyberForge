# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""System, dashboard, resource-monitoring, notification and audit endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import (
    AuditServiceDep,
    CurrentUser,
    DashboardServiceDep,
    DbSession,
    MonitorDep,
    Pagination,
    RequestCtx,
    SettingsDep,
    require,
)
from app.core.errors import NotFoundError
from app.core.permissions import Permission
from app.repositories.audit import AuditLogRepository
from app.repositories.infrastructure import ResourceSampleRepository, SystemSettingRepository
from app.repositories.lab import LabRepository
from app.schemas.common import MessageResponse, PageResponse
from app.schemas.system import (
    AuditLogResponse,
    AuditStatsResponse,
    DashboardSummary,
    NotificationCreate,
    NotificationResponse,
    ResourceAvailability,
    ResourceHistoryResponse,
    ResourceSnapshot,
    SystemInfoResponse,
    SystemSettingResponse,
    SystemSettingUpdate,
    UpdateInfo,
)
from app.services.audit_service import NotificationService

router = APIRouter(tags=["System"])


# =============================================================== dashboard


@router.get(
    "/dashboard",
    response_model=DashboardSummary,
    summary="Dashboard summary",
    description=(
        "Everything the dashboard renders in a single request: lab and container counts, "
        "host resources, dependency health, recent activity and start-capacity headroom.\n\n"
        "Deliberately one aggregate endpoint rather than six — a page load that fires six "
        "parallel requests costs more in round-trips and auth checks than this query batch."
    ),
)
async def dashboard(dashboard_service: DashboardServiceDep, user: CurrentUser) -> DashboardSummary:
    return DashboardSummary.model_validate(await dashboard_service.summary(user=user))


@router.get("/system/info", response_model=SystemInfoResponse, summary="Platform information")
async def system_info(
    dashboard_service: DashboardServiceDep, user: CurrentUser
) -> SystemInfoResponse:
    return SystemInfoResponse.model_validate(dashboard_service.system_info())


@router.get(
    "/system/updates",
    response_model=UpdateInfo,
    summary="Update availability",
    description=(
        "CyberForge never contacts a remote server to check for updates — this is a local-first "
        "platform. The response therefore always reports `check_performed: false`; the shape "
        "exists so an opt-in check can be added without an API change."
    ),
)
async def updates(dashboard_service: DashboardServiceDep, user: CurrentUser) -> UpdateInfo:
    return UpdateInfo.model_validate(dashboard_service.update_info())


# =============================================================== resources


@router.get(
    "/system/resources",
    response_model=ResourceSnapshot,
    summary="Host resource snapshot",
    description=(
        "CPU, memory, disk, I/O, the backend process footprint and Docker inventory.\n\n"
        "Samples are computed on demand and cached for a few seconds — an idle server runs no "
        "background poller at all (ADR-0009). `cpu.warming_up` is true for the first sample "
        "after boot, where the percentage is a since-boot average rather than an interval "
        "measurement."
    ),
)
async def resources(
    monitor: MonitorDep,
    _: Annotated[Any, Depends(require(Permission.METRICS_READ))],
    force: bool = Query(False, description="Bypass the short-lived cache."),
) -> ResourceSnapshot:
    return ResourceSnapshot.model_validate(await monitor.sample(force=force))


@router.get(
    "/system/resources/availability",
    response_model=ResourceAvailability,
    summary="Capacity headroom",
    description="Whether the host can accommodate another lab, and why not if it cannot.",
)
async def availability(
    monitor: MonitorDep,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.METRICS_READ))],
) -> ResourceAvailability:
    labs = LabRepository(session)
    active = await labs.list_by_status(["running", "sleeping", "provisioning"], limit=200)
    allocated = sum(
        lab.memory_limit_mb or sum(s.memory_limit_mb or 0 for s in lab.services) for lab in active
    )
    allocated_cpu = sum(lab.cpu_limit or 0.0 for lab in active)
    return ResourceAvailability.model_validate(
        await monitor.availability(allocated_memory_mb=allocated, allocated_cpu_cores=allocated_cpu)
    )


@router.get(
    "/system/resources/history",
    response_model=ResourceHistoryResponse,
    summary="Historical resource samples",
    description=(
        "Recorded samples over time. **Disabled by default** — historical recording requires "
        "`CYBERFORGE_RESOURCE_HISTORY_ENABLED=true`, because a background sampler conflicts with "
        "the low-idle-memory goal. When disabled, `enabled: false` is returned with an empty "
        "series rather than an error."
    ),
)
async def resource_history(
    session: DbSession,
    settings: SettingsDep,
    _: Annotated[Any, Depends(require(Permission.METRICS_READ))],
    hours: int = Query(6, ge=1, le=168),
) -> ResourceHistoryResponse:
    points: list[dict[str, Any]] = []
    if settings.resource_history_enabled:
        samples = await ResourceSampleRepository(session).recent(hours=hours)
        points = [
            {
                "captured_at": sample.captured_at,
                "cpu_percent": sample.cpu_percent,
                "memory_percent": sample.memory_percent,
                "memory_used_bytes": sample.memory_used_bytes,
                "disk_percent": sample.disk_percent,
                "containers_running": sample.containers_running,
                "labs_running": sample.labs_running,
            }
            for sample in samples
        ]
    return ResourceHistoryResponse(
        points=points,
        enabled=settings.resource_history_enabled,
        interval_seconds=settings.resource_history_interval_seconds,
        retention_hours=settings.resource_history_retention_hours,
    )


# ================================================================ settings


@router.get(
    "/system/settings",
    response_model=list[SystemSettingResponse],
    summary="Runtime settings",
    description="Administrator-editable settings. Non-public entries require `system:manage`.",
)
async def list_settings(
    session: DbSession,
    user: CurrentUser,
    category: str | None = None,
) -> list[SystemSettingResponse]:
    repo = SystemSettingRepository(session)
    can_see_all = user.has_permission(Permission.SYSTEM_MANAGE)
    settings_rows = await repo.list_by_category(category, public_only=not can_see_all)
    return [SystemSettingResponse.model_validate(row.to_dict()) for row in settings_rows]


@router.put(
    "/system/settings/{key}",
    response_model=SystemSettingResponse,
    summary="Update a runtime setting",
)
async def update_setting(
    key: str,
    payload: SystemSettingUpdate,
    session: DbSession,
    audit: AuditServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.SYSTEM_MANAGE))],
) -> SystemSettingResponse:
    repo = SystemSettingRepository(session)
    row = await repo.set_value(
        key, payload.value, description=payload.description, updated_by_id=user.id
    )
    await audit.record(
        "system.settings_updated",
        actor=user,
        resource_type="system_setting",
        resource_id=key,
        message=f"Setting '{key}' updated",
        request=request_ctx,
    )
    return SystemSettingResponse.model_validate(row.to_dict())


# =========================================================== notifications


@router.get(
    "/notifications",
    response_model=list[NotificationResponse],
    summary="Your notifications",
)
async def list_notifications(
    session: DbSession,
    user: CurrentUser,
    unread_only: bool = False,
    limit: int = Query(50, ge=1, le=200),
) -> list[NotificationResponse]:
    service = NotificationService(session)
    items = await service.list_for_user(user.id, unread_only=unread_only, limit=limit)
    return [
        NotificationResponse.model_validate({**n.to_dict(), "id": str(n.id), "is_read": n.is_read})
        for n in items
    ]


@router.get("/notifications/unread-count", summary="Unread notification count")
async def unread_count(session: DbSession, user: CurrentUser) -> dict[str, int]:
    return {"count": await NotificationService(session).unread_count(user.id)}


@router.post(
    "/notifications",
    response_model=NotificationResponse,
    summary="Create a notification",
    description="Administrator only. Omit `user_id` to broadcast to every user.",
)
async def create_notification(
    payload: NotificationCreate,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.SYSTEM_MANAGE))],
) -> NotificationResponse:
    from app.models.enums import NotificationCategory, NotificationLevel  # noqa: PLC0415

    service = NotificationService(session)
    notification = await service.notify(
        payload.title,
        body=payload.body,
        user_id=uuid.UUID(payload.user_id) if payload.user_id else None,
        level=NotificationLevel(payload.level),
        category=NotificationCategory(payload.category),
        action_url=payload.action_url,
        action_label=payload.action_label,
    )
    return NotificationResponse.model_validate(
        {**notification.to_dict(), "id": str(notification.id), "is_read": notification.is_read}
    )


@router.post(
    "/notifications/{notification_id}/read",
    response_model=NotificationResponse,
    summary="Mark a notification read",
)
async def mark_read(
    notification_id: uuid.UUID, session: DbSession, user: CurrentUser
) -> NotificationResponse:
    service = NotificationService(session)
    notification = await service.repo.get(notification_id)
    if notification is None or (notification.user_id and notification.user_id != user.id):
        raise NotFoundError("Notification", notification_id)
    await service.mark_read(notification)
    return NotificationResponse.model_validate(
        {**notification.to_dict(), "id": str(notification.id), "is_read": True}
    )


@router.post("/notifications/read-all", response_model=MessageResponse, summary="Mark all read")
async def mark_all_read(session: DbSession, user: CurrentUser) -> MessageResponse:
    count = await NotificationService(session).mark_all_read(user.id)
    return MessageResponse(message="Notifications marked read", detail=f"{count} updated")


@router.delete(
    "/notifications/{notification_id}",
    response_model=MessageResponse,
    summary="Delete a notification",
)
async def delete_notification(
    notification_id: uuid.UUID, session: DbSession, user: CurrentUser
) -> MessageResponse:
    service = NotificationService(session)
    notification = await service.repo.get(notification_id)
    if notification is None or (notification.user_id and notification.user_id != user.id):
        raise NotFoundError("Notification", notification_id)
    await service.delete(notification)
    return MessageResponse(message="Notification deleted")


# ================================================================== audit


@router.get(
    "/audit",
    response_model=PageResponse[AuditLogResponse],
    summary="Search the audit trail",
    description=(
        "The append-only security record. Entries are never updated or deleted through the API "
        "(ADR-0016), and actor identity is denormalised so the trail survives account deletion."
    ),
)
async def search_audit(
    session: DbSession,
    params: Pagination,
    _: Annotated[Any, Depends(require(Permission.AUDIT_READ))],
    actor_id: uuid.UUID | None = None,
    action: str | None = None,
    action_prefix: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    result: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> PageResponse[AuditLogResponse]:
    page = await AuditLogRepository(session).search(
        params,
        actor_id=actor_id,
        action=action,
        action_prefix=action_prefix,
        resource_type=resource_type,
        resource_id=resource_id,
        result=result,
        since=since,
        until=until,
    )
    items = [
        AuditLogResponse.model_validate(
            {
                **entry.to_dict(),
                "id": str(entry.id),
                "actor_id": str(entry.actor_id) if entry.actor_id else None,
            }
        )
        for entry in page.items
    ]
    return PageResponse.from_page(page, items)


@router.get("/audit/stats", response_model=AuditStatsResponse, summary="Audit statistics")
async def audit_stats(
    audit: AuditServiceDep,
    _: Annotated[Any, Depends(require(Permission.AUDIT_READ))],
) -> AuditStatsResponse:
    return AuditStatsResponse.model_validate(await audit.stats())
