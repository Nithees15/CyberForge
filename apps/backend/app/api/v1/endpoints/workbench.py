# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Exposure and the payload workbench.

Both hang off a lab. Exposure opens a host port (instructor+, gated, audited,
time-boxed); the workbench sends crafted HTTP from *inside* the lab and opens
nothing (researcher+). See ADR-0063 and ADR-0064.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import DbSession, LabServiceDep, RequestCtx, SettingsDep, require
from app.core.permissions import Permission
from app.schemas.common import MessageResponse
from app.schemas.workbench import (
    ExposureCreate,
    ExposureResponse,
    PayloadResponse,
    SavedRequestCreate,
    SavedRequestResponse,
    WorkbenchRequest,
    WorkbenchResponse,
)
from app.services.exposure_service import ExposureService, _exposure_summary
from app.services.workbench_service import WorkbenchService

router = APIRouter(tags=["Workbench"])


# --------------------------------------------------------------- exposure


@router.post(
    "/labs/{lab_id}/exposures",
    response_model=ExposureResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Expose a lab service to the host",
    description=(
        "Publishes one service on a host port, on a dedicated routed network, "
        "until it expires.\n\n"
        "Opens a hole in the isolation default (ADR-0033), so it needs "
        "`CYBERFORGE_EXPOSURE_ENABLED=1`, the `exposure:manage` permission, a "
        "stated reason and an expiry — and writes an audit record.\n\n"
        "`restart_required` is true on create: a published port is fixed at "
        "container-create time, so the exposure is not live until the lab "
        "restarts. The backend never joins the lab network to reach the service "
        "(ADR-0063)."
    ),
    responses={409: {"description": "Exposure disabled, lab not running, or already exposed."}},
)
async def create_exposure(
    lab_id: uuid.UUID,
    payload: ExposureCreate,
    labs: LabServiceDep,
    session: DbSession,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.EXPOSURE_MANAGE))],
) -> ExposureResponse:
    lab = await labs.get(lab_id)
    exposure, restart_required = await ExposureService(session).create(
        lab,
        service_name=payload.service_name,
        container_port=payload.container_port,
        reason=payload.reason,
        ttl_minutes=payload.ttl_minutes,
        actor=user,
        request=request_ctx,
    )
    return ExposureResponse.model_validate(
        {**_exposure_summary(exposure), "restart_required": restart_required}
    )


@router.get(
    "/labs/{lab_id}/exposures",
    response_model=list[ExposureResponse],
    summary="Active exposures for a lab",
)
async def list_exposures(
    lab_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.LAB_READ))],
) -> list[ExposureResponse]:
    return [
        ExposureResponse.model_validate(_exposure_summary(row))
        for row in await ExposureService(session).list_active(lab_id=lab_id)
    ]


@router.delete(
    "/exposures/{exposure_id}",
    response_model=MessageResponse,
    summary="Revoke an exposure",
)
async def revoke_exposure(
    exposure_id: uuid.UUID,
    session: DbSession,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.EXPOSURE_MANAGE))],
) -> MessageResponse:
    service = ExposureService(session)
    exposure = await service.get(exposure_id)
    restart = await service.revoke(exposure, reason="manual", actor=user, request=request_ctx)
    return MessageResponse(
        message="Exposure revoked." + (" Restart the lab to close the port." if restart else "")
    )


# --------------------------------------------------------------- workbench


@router.post(
    "/labs/{lab_id}/workbench/send",
    response_model=WorkbenchResponse,
    summary="Send a crafted request to a lab service",
    description=(
        "Fires one HTTP request and returns the status, headers and body.\n\n"
        "The request runs from **inside** the lab, from a running container on "
        "the lab's own network — so an isolated lab is fully testable and "
        "nothing about the isolation model bends (ADR-0064). This is what "
        '"how do I access the player service" turned out to mean: a way to '
        "poke the target, not a shell into it."
    ),
)
async def workbench_send(
    lab_id: uuid.UUID,
    payload: WorkbenchRequest,
    labs: LabServiceDep,
    session: DbSession,
    settings: SettingsDep,
    _: Annotated[Any, Depends(require(Permission.WORKBENCH_USE))],
) -> WorkbenchResponse:
    lab = await labs.get(lab_id)
    result = await WorkbenchService(session, settings=settings).send(
        lab,
        service_name=payload.service_name,
        method=payload.method,
        port=payload.port,
        path=payload.path,
        headers=payload.headers,
        body=payload.body,
    )
    return WorkbenchResponse.model_validate(result)


@router.get(
    "/workbench/requests",
    response_model=list[SavedRequestResponse],
    summary="List saved requests",
)
async def list_saved_requests(
    session: DbSession,
    user: Annotated[Any, Depends(require(Permission.WORKBENCH_USE))],
    lab_id: uuid.UUID | None = None,
) -> list[SavedRequestResponse]:
    return [
        SavedRequestResponse.model_validate(_saved_dict(row))
        for row in await WorkbenchService(session).list_saved(user, lab_id=lab_id)
    ]


@router.post(
    "/workbench/requests",
    response_model=SavedRequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Save a request",
)
async def save_request(
    payload: SavedRequestCreate,
    session: DbSession,
    user: Annotated[Any, Depends(require(Permission.WORKBENCH_USE))],
) -> SavedRequestResponse:
    data = payload.model_dump()
    data["lab_id"] = uuid.UUID(data["lab_id"]) if data.get("lab_id") else None
    row = await WorkbenchService(session).save(user, data)
    return SavedRequestResponse.model_validate(_saved_dict(row))


@router.delete(
    "/workbench/requests/{request_id}",
    response_model=MessageResponse,
    summary="Delete a saved request",
)
async def delete_saved_request(
    request_id: uuid.UUID,
    session: DbSession,
    user: Annotated[Any, Depends(require(Permission.WORKBENCH_USE))],
) -> MessageResponse:
    await WorkbenchService(session).delete_saved(request_id, actor=user)
    return MessageResponse(message="Saved request deleted")


@router.get(
    "/workbench/payloads",
    response_model=list[PayloadResponse],
    summary="The payload library",
)
async def list_payloads(
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.WORKBENCH_USE))],
    category: str | None = Query(None, max_length=48),
) -> list[PayloadResponse]:
    return [
        PayloadResponse.model_validate(
            {
                "id": str(row.id),
                "category": row.category,
                "name": row.name,
                "payload": row.payload,
                "description": row.description,
                "is_builtin": row.is_builtin,
            }
        )
        for row in await WorkbenchService(session).library(category=category)
    ]


def _saved_dict(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "lab_id": str(row.lab_id) if row.lab_id else None,
        "service_name": row.service_name,
        "method": row.method,
        "port": row.port,
        "path": row.path,
        "headers": row.headers,
        "body": row.body,
        "created_at": row.created_at,
    }
