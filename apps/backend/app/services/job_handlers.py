# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Registered background job handlers.

Every handler must be **idempotent**: the queue guarantees at-least-once
delivery, so a handler can and will run twice for the same payload after a
worker crash. Each one below either re-checks its precondition or performs a
naturally repeatable operation.

Importing this module is what registers the handlers, so ``app.main`` imports it
during startup.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.enums import LabStatus, NotificationCategory, NotificationLevel
from app.models.lab import Lab
from app.models.ops import Webhook
from app.models.user import User
from app.repositories.lab import LabRepository
from app.services.jobs import register_handler

logger = get_logger(__name__)


@register_handler("webhook.deliver")
async def deliver_webhook(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Deliver one webhook payload.

    Raising on failure is deliberate: it lets the queue's retry-with-backoff
    handle redelivery rather than reimplementing it here.
    """
    from app.services.webhook_service import WebhookService  # noqa: PLC0415

    webhook = await session.get(Webhook, uuid.UUID(payload["webhook_id"]))
    if webhook is None or not webhook.enabled or webhook.deleted_at is not None:
        return {"skipped": True, "reason": "webhook removed or disabled"}

    service = WebhookService(session)
    # `attempt` is informational here; the queue owns the real retry counter.
    succeeded = await service.deliver(webhook, payload["event"], payload["payload"], attempt=1)
    if not succeeded:
        raise RuntimeError(f"Delivery to {webhook.url} failed (see webhook_deliveries)")
    return {"delivered": True, "status_code": webhook.last_status_code}


@register_handler("lab.auto_sleep")
async def auto_sleep_idle_labs(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Sleep running labs that have been idle past their threshold.

    Sleep rather than stop: it frees CPU while preserving in-container state,
    so an unattended lab costs nothing but is instantly resumable. Stopping
    would destroy work the user may not have finished.
    """
    from app.services.audit_service import NotificationService  # noqa: PLC0415
    from app.services.lab_lifecycle import LabLifecycleService  # noqa: PLC0415

    repo = LabRepository(session)
    lifecycle = LabLifecycleService(session)
    notifications = NotificationService(session)

    if not lifecycle.docker.available:
        return {"skipped": True, "reason": "docker unavailable"}

    candidates = await repo.list_all(status=LabStatus.RUNNING.value)
    slept: list[str] = []
    now = utcnow()

    for lab in candidates:
        if not lab.auto_sleep_minutes or lab.last_activity_at is None:
            continue
        idle_for = (now - lab.last_activity_at).total_seconds() / 60
        if idle_for < lab.auto_sleep_minutes:
            continue

        owner = await session.get(User, lab.owner_id)
        if owner is None:
            continue

        try:
            result = await lifecycle.sleep(lab, actor=owner)
        except Exception as exc:  # noqa: BLE001 — one lab must not stop the sweep
            logger.warning("auto_sleep_failed", lab=lab.slug, error=str(exc))
            continue

        if result.ok:
            slept.append(lab.slug)
            await notifications.notify(
                f"Lab '{lab.name}' was put to sleep",
                body=(
                    f"It was idle for {int(idle_for)} minutes, past its "
                    f"{lab.auto_sleep_minutes}-minute threshold. CPU has been released; "
                    "memory and in-container state are preserved. Resume it any time."
                ),
                user_id=lab.owner_id,
                level=NotificationLevel.INFO,
                category=NotificationCategory.LAB,
                action_url=f"/labs/{lab.id}",
                dedupe_key=f"auto-sleep:{lab.id}",
            )

    if slept:
        logger.info("auto_sleep_swept", count=len(slept), labs=slept)
    return {"slept": slept, "examined": len(candidates)}


@register_handler("lab.snapshot")
async def create_snapshot(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Create a snapshot asynchronously.

    Idempotent through the snapshot name: a retry finds the existing snapshot
    and returns it rather than creating a duplicate.
    """
    from app.schemas.lab import SnapshotCreate  # noqa: PLC0415
    from app.services.snapshot_service import SnapshotService  # noqa: PLC0415

    repo = LabRepository(session)
    lab = await repo.get_full(uuid.UUID(payload["lab_id"]))
    if lab is None:
        return {"skipped": True, "reason": "lab no longer exists"}

    service = SnapshotService(session)
    name = payload["name"]

    if await service.repo.name_exists(lab.id, name):
        return {"skipped": True, "reason": "snapshot already exists", "name": name}

    actor = await session.get(User, uuid.UUID(payload["actor_id"]))
    if actor is None:
        return {"skipped": True, "reason": "requesting user no longer exists"}

    snapshot = await service.create(
        lab, SnapshotCreate(name=name, description=payload.get("description")), actor=actor
    )
    return {"snapshot_id": str(snapshot.id), "size_bytes": snapshot.size_bytes}


@register_handler("image.scan")
async def scan_image(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Scan a container image and cache the result."""
    from app.services.scanner_service import ScannerService  # noqa: PLC0415
    from app.services.webhook_service import WebhookService  # noqa: PLC0415

    service = ScannerService(session)
    scan = await service.scan(payload["reference"], force=bool(payload.get("force")))

    if scan.status == "completed":
        await WebhookService(session).dispatch(
            "image_scan.completed",
            {
                "reference": scan.reference,
                "critical": scan.critical_count,
                "high": scan.high_count,
                "worst_severity": scan.worst_severity,
            },
        )

    return {
        "status": scan.status,
        "critical": scan.critical_count,
        "high": scan.high_count,
        "total": scan.total_count,
    }


@register_handler("image.build")
async def build_image(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Build an image from a stored Dockerfile.

    Unusually for a handler, this **ignores the session it is given**. A build
    can run for twenty minutes and `db_pool_size` is 5; participating in the
    worker's transaction would hold a fifth of the pool open for the duration
    and block every other query behind it. `run_build` opens its own short
    transactions to flush log chunks instead.

    The at-least-once guard lives in `run_build`: the queue can deliver twice,
    and a build is not idempotent — a second run would rebuild, re-tag, and
    overwrite the first one's log (ADR-0038).
    """
    import uuid as _uuid  # noqa: PLC0415

    from app.services.image_build_service import run_build  # noqa: PLC0415

    return await run_build(session, _uuid.UUID(str(payload["build_id"])))


@register_handler("maintenance.reap_exposures")
async def reap_exposures(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Revoke every exposure past its expiry.

    A time-boxed hole that outlives its box is just a hole, so this is the
    mechanism that makes the expiry mean anything (ADR-0063).
    """
    from app.services.exposure_service import ExposureService  # noqa: PLC0415

    return {"reaped": await ExposureService(session).reap()}


@register_handler("maintenance.anchor_audit_chain")
async def anchor_audit_chain(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Publish the audit chain head off-host.

    Idempotent: publishing the same head twice is harmless, and re-publishing
    after a crash is preferable to a gap in the anchor record.
    """
    from app.services.audit_service import AuditService  # noqa: PLC0415
    from app.services.webhook_service import WebhookService  # noqa: PLC0415

    head = await AuditService(session).anchor_chain()
    await WebhookService(session).dispatch(
        "audit.chain_anchor",
        {
            "sequence": head["sequence"],
            "entry_hash": head["entry_hash"],
            "recorded_at": head["recorded_at"],
        },
    )
    return {"sequence": head["sequence"], "entry_hash": head["entry_hash"]}


@register_handler("maintenance.retention")
async def apply_retention(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Prune expired and aged-out records.

    One handler for all retention so there is a single place to reason about
    what CyberForge deletes automatically.
    """
    from app.repositories.audit import ActivityRepository  # noqa: PLC0415
    from app.repositories.infrastructure import (  # noqa: PLC0415
        NotificationRepository,
        ResourceSampleRepository,
    )
    from app.repositories.user import RefreshTokenRepository  # noqa: PLC0415
    from app.services.jobs import purge_old_jobs  # noqa: PLC0415
    from app.services.quota_service import QuotaService  # noqa: PLC0415
    from app.services.storage.service import StorageService  # noqa: PLC0415
    from app.services.webhook_service import WebhookService  # noqa: PLC0415

    settings = get_settings()
    removed: dict[str, int] = {}

    removed["expired_refresh_tokens"] = await RefreshTokenRepository(session).purge_expired()
    removed["read_notifications"] = await NotificationRepository(session).purge_older_than(30)
    removed["old_activities"] = await ActivityRepository(session).purge_older_than(90)
    removed["resource_samples"] = await ResourceSampleRepository(session).purge_older_than(
        hours=settings.resource_history_retention_hours
    )
    removed["expired_storage_objects"] = await StorageService(session).purge_expired()
    removed["webhook_deliveries"] = await WebhookService(session).purge_old_deliveries(
        days=settings.webhook_delivery_retention_days
    )
    removed["finished_jobs"] = await purge_old_jobs(session, hours=settings.jobs_retention_hours)
    removed["expired_role_grants"] = await QuotaService(session).purge_expired_assignments()

    # Audit logs are deliberately absent: they are append-only and never
    # auto-deleted (ADR-0016).
    logger.info("retention_applied", **removed)
    return removed


@register_handler("maintenance.reconcile_labs")
async def reconcile_labs(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Refresh lab state from Docker.

    Containers die, get stopped externally, or vanish. Without periodic
    reconciliation the UI keeps showing a "running" lab whose containers no
    longer exist.
    """
    from app.services.lab_lifecycle import LabLifecycleService  # noqa: PLC0415

    lifecycle = LabLifecycleService(session)
    if not lifecycle.docker.available:
        return {"skipped": True, "reason": "docker unavailable"}

    repo = LabRepository(session)
    labs = await repo.list_by_status(
        [LabStatus.RUNNING.value, LabStatus.SLEEPING.value, LabStatus.PROVISIONING.value],
        limit=200,
    )
    changed = 0
    for lab in labs:
        before = lab.status
        await lifecycle.reconcile(lab)
        if lab.status != before:
            changed += 1
    return {"examined": len(labs), "changed": changed}


@register_handler("maintenance.resource_sample")
async def record_resource_sample(session: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
    """Record one host-resource observation.

    Only scheduled when resource history is enabled — an idle server must run
    no periodic work at all (ADR-0009).
    """
    from app.models.system import ResourceSample  # noqa: PLC0415
    from app.services.resource_monitor import get_resource_monitor  # noqa: PLC0415

    monitor = get_resource_monitor()
    sample = await monitor.sample(force=True)
    disks = sample.get("disks") or [{}]
    primary = disks[0] if disks else {}
    docker_info = sample.get("docker", {})

    running = await session.execute(
        sa.select(sa.func.count())
        .select_from(Lab)
        .where(Lab.status == LabStatus.RUNNING.value, Lab.deleted_at.is_(None))
    )

    session.add(
        ResourceSample(
            cpu_percent=sample["cpu"]["percent"],
            cpu_count=sample["cpu"]["count_logical"],
            load_average_1m=(sample["cpu"].get("load_average") or [None])[0],
            memory_total_bytes=sample["memory"]["total_bytes"],
            memory_used_bytes=sample["memory"]["used_bytes"],
            memory_percent=sample["memory"]["percent"],
            swap_used_bytes=sample["memory"]["swap_used_bytes"],
            disk_total_bytes=primary.get("total_bytes", 0),
            disk_used_bytes=primary.get("used_bytes", 0),
            disk_percent=primary.get("percent", 0.0),
            process_rss_bytes=sample["process"]["rss_bytes"],
            containers_running=docker_info.get("containers_running", 0),
            containers_total=docker_info.get("containers_total", 0),
            labs_running=int(running.scalar_one()),
            detail={"disks": sample.get("disks", [])},
        )
    )
    return {"recorded": True}


# ------------------------------------------------------------------ scheduler


#: Recurring work: ``(job kind, interval seconds, enabled predicate)``.
#: Deliberately small — every entry here is work an otherwise-idle server does.
RECURRING_JOBS: tuple[tuple[str, int], ...] = (
    ("lab.auto_sleep", 300),
    ("maintenance.reconcile_labs", 600),
    ("maintenance.retention", 3600),
    # Hourly: frequent enough to bound how much an attacker could rewrite
    # unnoticed, rare enough to be invisible on an idle server.
    ("maintenance.anchor_audit_chain", 3600),
    # Every 5 minutes: fine-grained enough that an expiry means roughly what it
    # says, cheap enough to be invisible.
    ("maintenance.reap_exposures", 300),
)


async def schedule_recurring(session: AsyncSession) -> int:
    """Enqueue due recurring jobs.

    Uses the dedupe key to guarantee only one instance of each recurring job is
    ever pending, so calling this repeatedly (or from several workers) is safe.
    """
    from app.services.jobs import enqueue  # noqa: PLC0415

    scheduled = 0

    # ``maintenance.resource_sample`` is deliberately absent: when resource
    # history is enabled the API already runs a dedicated sampling loop, and
    # scheduling it here as well would record every sample twice. The handler
    # stays registered so an operator can enqueue one on demand.
    for kind, interval in RECURRING_JOBS:
        job = await enqueue(
            session,
            kind,
            {},
            run_after_seconds=interval,
            priority=300,  # lowest: never delay user-facing work
            dedupe_key=f"recurring:{kind}",
            max_attempts=2,
        )
        if job is not None:
            scheduled += 1
    return scheduled
