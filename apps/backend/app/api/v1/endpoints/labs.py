# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Lab management endpoints: CRUD, search, lifecycle, snapshots, import/export."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query, status

from app.api.deps import (
    CurrentUser,
    LabDep,
    LabServiceDep,
    LifecycleServiceDep,
    OptionalUser,
    OwnedLabDep,
    Pagination,
    RequestCtx,
    SnapshotServiceDep,
    VerifyServiceDep,
    require,
)
from app.core.errors import NotFoundError
from app.core.permissions import Permission
from app.models.enums import LabAction
from app.schemas.common import MessageResponse, PageResponse
from app.schemas.lab import (
    InstantiateTemplateRequest,
    LabActionRequest,
    LabCloneRequest,
    LabCreate,
    LabExportResponse,
    LabImportRequest,
    LabResponse,
    LabServiceCreate,
    LabServiceResponse,
    LabServiceUpdate,
    LabStatusCounts,
    LabSummaryResponse,
    LabTemplateCreate,
    LabTemplateDetailResponse,
    LabTemplateResponse,
    LabUpdate,
    SnapshotCreate,
    SnapshotDetailResponse,
    SnapshotResponse,
    SnapshotRestoreRequest,
    TagWithCount,
    VerifyRequest,
    VerifyResponse,
)
from app.services import lab_state
from app.services.lab_service import snapshot_summary

router = APIRouter(prefix="/labs", tags=["Labs"])


# =============================================================== collections


@router.get(
    "",
    response_model=PageResponse[LabSummaryResponse],
    summary="List and search labs",
    description=(
        "Paginated lab list with filtering.\n\n"
        "Visibility is applied automatically: you always see your own labs, plus `shared` and "
        "`public` labs. Holders of `lab:manage_all` see everything. Anonymous callers see only "
        "`public` labs."
    ),
)
async def list_labs(
    labs: LabServiceDep,
    params: Pagination,
    user: OptionalUser,
    status_filter: Annotated[list[str] | None, Query(alias="status")] = None,
    category: Annotated[list[str] | None, Query()] = None,
    difficulty: Annotated[list[str] | None, Query()] = None,
    tags: Annotated[list[str] | None, Query()] = None,
    owner_id: uuid.UUID | None = None,
    favorites_only: bool = False,
    include_archived: bool = True,
) -> PageResponse[LabSummaryResponse]:
    page = await labs.search(
        params,
        user=user,
        status=status_filter,
        category=category,
        difficulty=difficulty,
        tags=tags,
        owner_id=owner_id,
        favorites_only=favorites_only,
        include_archived=include_archived,
    )
    favorite_ids = await labs.favorite_map(page.items, user)
    items = [
        LabSummaryResponse.model_validate(
            await labs.to_summary_dict(lab, favorite_ids=favorite_ids)
        )
        for lab in page.items
    ]
    return PageResponse.from_page(page, items)


@router.post(
    "",
    response_model=LabResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a lab",
    description="Creates a lab in `draft` status. No containers are provisioned until you start it.",
)
async def create_lab(
    payload: LabCreate,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_CREATE))],
) -> LabResponse:
    lab = await labs.create(payload, owner=user, request=request_ctx)
    return LabResponse.model_validate(await labs.to_detail_dict(lab, user=user))


@router.get(
    "/stats",
    response_model=LabStatusCounts,
    summary="Lab counts by status",
)
async def lab_stats(labs: LabServiceDep, user: CurrentUser) -> LabStatusCounts:
    return LabStatusCounts.model_validate(await labs.status_counts())


@router.get(
    "/state-machine",
    summary="Lab lifecycle state machine",
    description=(
        "The full `(status, action) -> status` transition table (ADR-0012). Published so clients "
        "can disable illegal actions instead of discovering them through a 409."
    ),
)
async def state_machine() -> dict[str, Any]:
    return {
        "transitions": lab_state.transition_graph(),
        "descriptions": {s.value: lab_state.describe(s) for s in lab_state.STATUS_DESCRIPTIONS},
        "editable_statuses": [s.value for s in lab_state.EDITABLE_STATUSES],
        "deletable_statuses": [s.value for s in lab_state.DELETABLE_STATUSES],
    }


@router.get(
    "/tags",
    response_model=list[TagWithCount],
    summary="Tag cloud",
)
async def list_tags(labs: LabServiceDep, user: CurrentUser) -> list[TagWithCount]:
    return [
        TagWithCount(
            id=str(tag.id),
            name=tag.name,
            color=tag.color,
            description=tag.description,
            lab_count=count,
        )
        for tag, count in await labs.tags.with_counts()
    ]


# ================================================================= templates


@router.get(
    "/templates",
    response_model=PageResponse[LabTemplateResponse],
    summary="List lab templates",
    description=(
        "Discovery for external catalogues. Every filter is combinable, and "
        "`slug` is stable — an external index can deep-link a template by slug "
        "and rely on it not drifting.\n\n"
        "`tag` and `attack` match one entry exactly; `attack` takes a technique "
        "id such as `T1190`."
    ),
)
async def list_templates(
    labs: LabServiceDep,
    params: Pagination,
    user: CurrentUser,
    category: str | None = None,
    difficulty: str | None = None,
    tag: str | None = None,
    attack: str | None = Query(None, description="ATT&CK technique id, e.g. T1190."),
    q: str | None = Query(None, max_length=120, description="Match name, slug or summary."),
) -> PageResponse[LabTemplateResponse]:
    page = await labs.list_templates(
        params, category=category, difficulty=difficulty, tag=tag, attack=attack, query=q
    )
    items = [
        LabTemplateResponse.model_validate(
            {
                **template.to_dict(),
                "id": str(template.id),
                "service_count": len((template.spec or {}).get("services", [])),
            }
        )
        for template in page.items
    ]
    return PageResponse.from_page(page, items)


@router.get(
    "/templates/attack-coverage",
    summary="ATT&CK techniques covered by the available templates",
    description=(
        "Technique **ids** only — names are revised between ATT&CK versions "
        "while ids are stable, so a client that wants names should resolve them "
        "against the ATT&CK release it is rendering.\n\n"
        "Declared **before** `/templates/{template_id}` so the literal path "
        "wins over the parameterised one."
    ),
)
async def attack_coverage(labs: LabServiceDep, user: CurrentUser) -> dict[str, Any]:
    return await labs.attack_coverage()


@router.post(
    "/templates",
    response_model=LabTemplateDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a lab template",
)
async def create_template(
    payload: LabTemplateCreate,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.TEMPLATE_WRITE))],
) -> LabTemplateDetailResponse:
    template = await labs.create_template(payload, actor=user, request=request_ctx)
    return LabTemplateDetailResponse.model_validate(
        {
            **template.to_dict(),
            "id": str(template.id),
            "service_count": len((template.spec or {}).get("services", [])),
        }
    )


@router.get(
    "/templates/{template_id}",
    response_model=LabTemplateDetailResponse,
    summary="Get a lab template",
)
async def get_template(
    template_id: uuid.UUID, labs: LabServiceDep, user: CurrentUser
) -> LabTemplateDetailResponse:
    template = await labs.get_template(template_id)
    return LabTemplateDetailResponse.model_validate(
        {
            **template.to_dict(),
            "id": str(template.id),
            "service_count": len((template.spec or {}).get("services", [])),
        }
    )


@router.post(
    "/templates/{template_id}/instantiate",
    response_model=LabResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a lab from a template",
)
async def instantiate_template(
    template_id: uuid.UUID,
    payload: InstantiateTemplateRequest,
    labs: LabServiceDep,
    lifecycle: LifecycleServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_CREATE))],
) -> LabResponse:
    template = await labs.get_template(template_id)
    lab = await labs.instantiate_template(template, payload, owner=user, request=request_ctx)
    if payload.start_immediately:
        await lifecycle.start(lab, actor=user, request=request_ctx)
        lab = await labs.get(lab.id, user=user)
    return LabResponse.model_validate(await labs.to_detail_dict(lab, user=user))


# ==================================================================== import


@router.post(
    "/import",
    response_model=LabResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Import a lab",
    description=(
        "Recreates a lab from a document produced by `GET /labs/{id}/export`. "
        "Imported labs are always created as `private` and in `draft` status."
    ),
)
async def import_lab(
    payload: LabImportRequest,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_IMPORT))],
) -> LabResponse:
    lab = await labs.import_lab(payload, owner=user, request=request_ctx)
    return LabResponse.model_validate(await labs.to_detail_dict(lab, user=user))


# ============================================================== single lab


@router.get(
    "/{lab_id}",
    response_model=LabResponse,
    summary="Get a lab",
    description="Full lab detail including services and the currently-legal lifecycle actions.",
)
async def get_lab(lab: LabDep, labs: LabServiceDep, user: OptionalUser) -> LabResponse:
    return LabResponse.model_validate(await labs.to_detail_dict(lab, user=user))


@router.patch(
    "/{lab_id}",
    response_model=LabResponse,
    summary="Update a lab",
    description=(
        "Partial update. Only permitted while the lab is in `draft`, `stopped` or `error` — "
        "editing a running lab would desynchronise the definition from its containers."
    ),
)
async def update_lab(
    payload: LabUpdate,
    lab: OwnedLabDep,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_UPDATE))],
) -> LabResponse:
    updated = await labs.update(lab, payload, actor=user, request=request_ctx)
    return LabResponse.model_validate(await labs.to_detail_dict(updated, user=user))


@router.delete(
    "/{lab_id}",
    response_model=MessageResponse,
    summary="Delete a lab",
    description=(
        "Soft-deletes by default (recoverable via `POST /labs/{id}/restore`). "
        "`hard=true` deletes permanently and requires `lab:manage_all`."
    ),
)
async def delete_lab(
    lab: OwnedLabDep,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_DELETE))],
    hard: bool = False,
) -> MessageResponse:
    if hard and not user.has_permission(Permission.LAB_MANAGE_ALL):
        hard = False  # silently downgrade rather than fail — the intent is still met
    await labs.delete(lab, actor=user, hard=hard, request=request_ctx)
    return MessageResponse(
        message="Lab deleted",
        detail="Permanently removed" if hard else "Soft-deleted; it can be restored",
    )


@router.post(
    "/{lab_id}/restore",
    response_model=LabResponse,
    summary="Restore a soft-deleted lab",
)
async def restore_lab(
    lab_id: uuid.UUID,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_DELETE))],
) -> LabResponse:
    lab = await labs.restore(lab_id, actor=user, request=request_ctx)
    return LabResponse.model_validate(await labs.to_detail_dict(lab, user=user))


@router.post(
    "/{lab_id}/clone",
    response_model=LabResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Clone a lab",
    description="Duplicates the definition. The clone is always `private` and starts in `draft`.",
)
async def clone_lab(
    payload: LabCloneRequest,
    lab: LabDep,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_CREATE))],
) -> LabResponse:
    clone = await labs.clone(lab, payload, actor=user, request=request_ctx)
    return LabResponse.model_validate(await labs.to_detail_dict(clone, user=user))


@router.get(
    "/{lab_id}/export",
    response_model=LabExportResponse,
    summary="Export a lab",
    description=(
        "Produces a portable, checksummed JSON document. Runtime identifiers "
        "(container ids, Docker network ids) are excluded — they are meaningless elsewhere."
    ),
)
async def export_lab(
    lab: LabDep,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_EXPORT))],
) -> LabExportResponse:
    return LabExportResponse.model_validate(await labs.export(lab, actor=user, request=request_ctx))


@router.post(
    "/{lab_id}/favorite",
    response_model=MessageResponse,
    summary="Add or remove a favourite",
)
async def toggle_favorite(
    lab: LabDep,
    labs: LabServiceDep,
    user: CurrentUser,
    favorite: bool = Body(True, embed=True),
) -> MessageResponse:
    result = await labs.set_favorite(lab, user, favorite=favorite)
    return MessageResponse(message="Favourited" if result else "Unfavourited")


# ================================================================= lifecycle


@router.post(
    "/{lab_id}/actions/{action}",
    summary="Run a lifecycle action",
    description=(
        "Executes a lifecycle verb: `start`, `stop`, `sleep`, `resume`, `restart`, `archive` "
        "or `unarchive`.\n\n"
        "**sleep** pauses containers — CPU is released, memory is retained, in-container state "
        "survives.\n"
        "**stop** stops containers — memory is released; volumes are retained.\n\n"
        "Illegal transitions return `409` with both the current state and the allowed actions."
    ),
    responses={
        409: {"description": "The action is not legal from the lab's current state."},
        503: {"description": "Docker is unavailable, or the host lacks capacity."},
    },
)
async def lab_action(
    action: LabAction,
    lab: OwnedLabDep,
    lifecycle: LifecycleServiceDep,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_CONTROL))],
    payload: LabActionRequest | None = None,
) -> dict[str, Any]:
    result = await lifecycle.dispatch(
        lab,
        action,
        actor=user,
        force=payload.force if payload else False,
        request=request_ctx,
    )
    refreshed = await labs.get(lab.id, user=user)
    return {
        "result": result.to_dict(),
        "lab": await labs.to_detail_dict(refreshed, user=user),
    }


@router.post(
    "/{lab_id}/reconcile",
    response_model=LabResponse,
    summary="Reconcile with Docker",
    description=(
        "Refreshes the lab's recorded state from the Docker engine. Useful when containers "
        "have been stopped or removed outside CyberForge."
    ),
)
async def reconcile_lab(
    lab: LabDep,
    lifecycle: LifecycleServiceDep,
    labs: LabServiceDep,
    user: CurrentUser,
) -> LabResponse:
    await lifecycle.reconcile(lab)
    refreshed = await labs.get(lab.id, user=user)
    return LabResponse.model_validate(await labs.to_detail_dict(refreshed, user=user))


@router.post(
    "/{lab_id}/verify",
    response_model=VerifyResponse,
    summary="Check whether the lab's objective has been met",
    description=(
        "Evaluates the `success_check` the lab declares, turning an exercise "
        "into a self-graded one.\n\n"
        "HTTP and TCP checks run **from inside the lab's own network**, so they "
        "work on an isolated lab and need no published port — a lab does not "
        "have to be exposed to be gradeable.\n\n"
        "A lab with no declared check answers `unverifiable: true`, which is "
        "neither a pass nor a failure."
    ),
)
async def verify_lab(
    lab: LabDep,
    verifier: VerifyServiceDep,
    user: CurrentUser,
    payload: VerifyRequest | None = None,
) -> VerifyResponse:
    result = await verifier.verify(lab, answer=payload.answer if payload else None)
    return VerifyResponse.model_validate(result)


# ================================================================== services


@router.post(
    "/{lab_id}/services",
    response_model=LabServiceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a service to a lab",
)
async def add_service(
    payload: LabServiceCreate,
    lab: OwnedLabDep,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_UPDATE))],
) -> LabServiceResponse:
    service = await labs.add_service(lab, payload, actor=user, request=request_ctx)
    return LabServiceResponse.model_validate(
        {**service.to_dict(), "id": str(service.id), "lab_id": str(service.lab_id)}
    )


@router.patch(
    "/{lab_id}/services/{service_id}",
    response_model=LabServiceResponse,
    summary="Update a lab service",
)
async def update_service(
    service_id: uuid.UUID,
    payload: LabServiceUpdate,
    lab: OwnedLabDep,
    labs: LabServiceDep,
    user: Annotated[Any, Depends(require(Permission.LAB_UPDATE))],
) -> LabServiceResponse:
    service = await labs.update_service(lab, service_id, payload, actor=user)
    return LabServiceResponse.model_validate(
        {**service.to_dict(), "id": str(service.id), "lab_id": str(service.lab_id)}
    )


@router.delete(
    "/{lab_id}/services/{service_id}",
    response_model=MessageResponse,
    summary="Remove a lab service",
)
async def delete_service(
    service_id: uuid.UUID,
    lab: OwnedLabDep,
    labs: LabServiceDep,
    user: Annotated[Any, Depends(require(Permission.LAB_UPDATE))],
) -> MessageResponse:
    await labs.delete_service(lab, service_id, actor=user)
    return MessageResponse(message="Service removed")


# ================================================================= snapshots


@router.get(
    "/{lab_id}/snapshots",
    response_model=list[SnapshotResponse],
    summary="List a lab's snapshots",
)
async def list_snapshots(
    lab: LabDep, snapshots: SnapshotServiceDep, user: CurrentUser
) -> list[SnapshotResponse]:
    return [
        SnapshotResponse.model_validate(snapshot_summary(s))
        for s in await snapshots.list_for_lab(lab.id)
    ]


@router.post(
    "/{lab_id}/snapshots",
    response_model=SnapshotDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a snapshot",
    description=(
        "Captures the lab **definition** plus runtime metadata (service specs, image references, "
        "network layout, status at capture).\n\n"
        "**Scope:** v1 does not capture container filesystems or volume contents. The manifest "
        "records `captures_volume_data: false` so restores never over-promise."
    ),
)
async def create_snapshot(
    payload: SnapshotCreate,
    lab: OwnedLabDep,
    snapshots: SnapshotServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_SNAPSHOT))],
) -> SnapshotDetailResponse:
    snapshot = await snapshots.create(lab, payload, actor=user, request=request_ctx)
    return SnapshotDetailResponse.model_validate(
        {
            **snapshot_summary(snapshot),
            "manifest": snapshot.manifest,
            "storage_key": snapshot.storage_key,
        }
    )


@router.get(
    "/{lab_id}/snapshots/{snapshot_id}",
    response_model=SnapshotDetailResponse,
    summary="Get a snapshot",
)
async def get_snapshot(
    snapshot_id: uuid.UUID, lab: LabDep, snapshots: SnapshotServiceDep, user: CurrentUser
) -> SnapshotDetailResponse:
    snapshot = await snapshots.get(snapshot_id)
    if snapshot.lab_id != lab.id:
        raise NotFoundError("Snapshot", snapshot_id)
    return SnapshotDetailResponse.model_validate(
        {
            **snapshot_summary(snapshot),
            "manifest": snapshot.manifest,
            "storage_key": snapshot.storage_key,
        }
    )


@router.post(
    "/{lab_id}/snapshots/{snapshot_id}/restore",
    response_model=LabResponse,
    summary="Restore a snapshot",
    description=(
        "Replaces the lab definition with the snapshot's. The lab must be stopped. "
        "A safety snapshot of the current state is taken first unless disabled."
    ),
)
async def restore_snapshot(
    snapshot_id: uuid.UUID,
    payload: SnapshotRestoreRequest,
    lab: OwnedLabDep,
    snapshots: SnapshotServiceDep,
    labs: LabServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_SNAPSHOT))],
) -> LabResponse:
    snapshot = await snapshots.get(snapshot_id)
    if snapshot.lab_id != lab.id:
        raise NotFoundError("Snapshot", snapshot_id)
    restored = await snapshots.restore(snapshot, payload, actor=user, request=request_ctx)
    return LabResponse.model_validate(await labs.to_detail_dict(restored, user=user))


@router.delete(
    "/{lab_id}/snapshots/{snapshot_id}",
    response_model=MessageResponse,
    summary="Delete a snapshot",
)
async def delete_snapshot(
    snapshot_id: uuid.UUID,
    lab: OwnedLabDep,
    snapshots: SnapshotServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.LAB_SNAPSHOT))],
    hard: bool = False,
) -> MessageResponse:
    snapshot = await snapshots.get(snapshot_id)
    if snapshot.lab_id != lab.id:
        raise NotFoundError("Snapshot", snapshot_id)
    await snapshots.delete(snapshot, actor=user, hard=hard, request=request_ctx)
    return MessageResponse(message="Snapshot deleted")
