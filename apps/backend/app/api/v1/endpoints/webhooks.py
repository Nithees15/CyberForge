# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Outbound webhooks.

Every delivery carries an HMAC-SHA256 signature over the timestamp and body.
Without verifying it a receiver has no way to tell a real event from anyone who
learned the URL, so the signing recipe is documented on the list endpoint.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, RequestCtx, WebhookServiceDep, require
from app.core.errors import NotFoundError
from app.core.permissions import Permission
from app.db.base import utcnow
from app.models.ops import Webhook, WebhookDelivery
from app.schemas.common import MessageResponse
from app.schemas.enterprise import (
    WebhookCreate,
    WebhookCreatedResponse,
    WebhookDeliveryResponse,
    WebhookResponse,
    WebhookUpdate,
)
from app.services.audit_service import AuditService
from app.services.webhook_service import WEBHOOK_EVENTS

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])


def _webhook_dict(hook: Webhook) -> dict[str, Any]:
    return {
        "id": str(hook.id),
        "name": hook.name,
        "url": hook.url,
        "events": list(hook.events or []),
        "enabled": hook.enabled,
        "consecutive_failures": hook.consecutive_failures,
        "disabled_reason": hook.disabled_reason,
        "last_delivery_at": hook.last_delivery_at,
        "last_status_code": hook.last_status_code,
        "created_at": hook.created_at,
    }


async def _load(session: AsyncSession, webhook_id: uuid.UUID) -> Webhook:
    hook = await session.get(Webhook, webhook_id)
    if hook is None or hook.deleted_at is not None:
        raise NotFoundError("Webhook", webhook_id)
    return hook


@router.get("/events", response_model=list[str], summary="Subscribable events")
async def list_events(
    _: Annotated[Any, Depends(require(Permission.WEBHOOK_READ))],
) -> list[str]:
    return list(WEBHOOK_EVENTS)


@router.get(
    "",
    response_model=list[WebhookResponse],
    summary="List webhooks",
    description=(
        "Signing recipe for receivers:\n\n"
        "```\n"
        'signature = HMAC_SHA256(secret, f"{timestamp}.{raw_body}")\n'
        "```\n\n"
        "sent as `X-CyberForge-Signature: sha256=<hex>` alongside "
        "`X-CyberForge-Timestamp` and `X-CyberForge-Event`. Compare in constant time and "
        "reject timestamps older than a few minutes to prevent replay."
    ),
)
async def list_webhooks(
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.WEBHOOK_READ))],
) -> list[WebhookResponse]:
    result = await session.execute(
        sa.select(Webhook).where(Webhook.deleted_at.is_(None)).order_by(Webhook.created_at.desc())
    )
    return [
        WebhookResponse.model_validate(_webhook_dict(h)) for h in result.unique().scalars().all()
    ]


@router.post(
    "",
    response_model=WebhookCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a webhook",
    description="The signing secret is returned **once**, in this response only.",
)
async def create_webhook(
    payload: WebhookCreate,
    webhooks: WebhookServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.WEBHOOK_MANAGE))],
) -> WebhookCreatedResponse:
    hook, secret = await webhooks.create(
        name=payload.name,
        url=payload.url,
        events=payload.events,
        created_by=actor,
        headers=payload.headers,
    )
    await AuditService(webhooks.session).record(
        "webhook.created",
        actor=actor,
        resource_type="webhook",
        resource_id=hook.id,
        resource_label=hook.name,
        message=f"Webhook '{hook.name}' created for {hook.url}",
        request=request_ctx,
    )
    return WebhookCreatedResponse.model_validate({**_webhook_dict(hook), "secret": secret})


@router.patch("/{webhook_id}", response_model=WebhookResponse, summary="Update a webhook")
async def update_webhook(
    webhook_id: uuid.UUID,
    payload: WebhookUpdate,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.WEBHOOK_MANAGE))],
) -> WebhookResponse:
    hook = await _load(session, webhook_id)
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(hook, field, value)
    # Re-enabling clears the failure state, otherwise one more failure would
    # immediately trip the auto-disable threshold again.
    if data.get("enabled"):
        hook.consecutive_failures = 0
        hook.disabled_reason = None
    await session.flush()
    return WebhookResponse.model_validate(_webhook_dict(hook))


@router.post(
    "/{webhook_id}/test",
    response_model=MessageResponse,
    summary="Send a test delivery",
    description="Delivers a `ping` event synchronously so a misconfiguration surfaces here.",
)
async def test_webhook(
    webhook_id: uuid.UUID,
    session: DbSession,
    webhooks: WebhookServiceDep,
    _: Annotated[Any, Depends(require(Permission.WEBHOOK_MANAGE))],
) -> MessageResponse:
    hook = await _load(session, webhook_id)
    succeeded = await webhooks.test(hook)
    return MessageResponse(
        message="Test delivery succeeded" if succeeded else "Test delivery failed",
        detail=(
            f"Receiver responded {hook.last_status_code}."
            if succeeded
            else "See the deliveries list for the error."
        ),
    )


@router.get(
    "/{webhook_id}/deliveries",
    response_model=list[WebhookDeliveryResponse],
    summary="Recent deliveries",
)
async def list_deliveries(
    webhook_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.WEBHOOK_READ))],
    limit: int = 50,
) -> list[WebhookDeliveryResponse]:
    await _load(session, webhook_id)
    result = await session.execute(
        sa.select(WebhookDelivery)
        .where(WebhookDelivery.webhook_id == webhook_id)
        .order_by(WebhookDelivery.created_at.desc())
        .limit(min(limit, 200))
    )
    return [
        WebhookDeliveryResponse.model_validate(
            {
                "id": str(d.id),
                "event": d.event,
                "attempt": d.attempt,
                "succeeded": d.succeeded,
                "status_code": d.status_code,
                "error": d.error,
                "duration_ms": d.duration_ms,
                "created_at": d.created_at,
            }
        )
        for d in result.unique().scalars().all()
    ]


@router.delete("/{webhook_id}", response_model=MessageResponse, summary="Delete a webhook")
async def delete_webhook(
    webhook_id: uuid.UUID,
    session: DbSession,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.WEBHOOK_MANAGE))],
) -> MessageResponse:
    hook = await _load(session, webhook_id)
    hook.deleted_at = utcnow()
    hook.enabled = False
    await session.flush()
    await AuditService(session).record(
        "webhook.deleted",
        actor=actor,
        resource_type="webhook",
        resource_id=hook.id,
        resource_label=hook.name,
        message=f"Webhook '{hook.name}' deleted",
        request=request_ctx,
    )
    return MessageResponse(message=f"Webhook '{hook.name}' deleted")
