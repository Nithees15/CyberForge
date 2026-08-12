# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Outbound webhooks with HMAC signing and bounded retry.

Every delivery is signed so a receiver can verify the payload actually came
from this CyberForge instance — without that, a webhook endpoint is an
unauthenticated write surface for anyone who learns the URL.

Delivery happens through the job queue rather than inline, so a slow or dead
receiver never delays the request that triggered the event.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.net_guard import BlockedAddressError, check_outbound_url, guarded_client
from app.db.base import utcnow
from app.models.ops import Webhook, WebhookDelivery
from app.models.user import User

logger = get_logger(__name__)

SIGNATURE_HEADER = "X-CyberForge-Signature"
EVENT_HEADER = "X-CyberForge-Event"
DELIVERY_HEADER = "X-CyberForge-Delivery"
TIMESTAMP_HEADER = "X-CyberForge-Timestamp"

#: Every event CyberForge can emit. Published so a subscriber can pick
#: precisely, rather than guessing from documentation.
WEBHOOK_EVENTS: tuple[str, ...] = (
    "lab.created",
    "lab.started",
    "lab.stopped",
    "lab.slept",
    "lab.resumed",
    "lab.archived",
    "lab.deleted",
    "lab.failed",
    "snapshot.created",
    "snapshot.restored",
    "finding.created",
    "finding.status_changed",
    "engagement.created",
    "engagement.completed",
    "user.created",
    "user.role_changed",
    "auth.login_failed",
    "auth.mfa_disabled",
    "auth.refresh_reuse_detected",
    "plugin.enabled",
    "plugin.disabled",
    "image_scan.completed",
    # Carries the audit chain head so a receiver can retain it off-host.
    "audit.chain_anchor",
    "resource.threshold_exceeded",
)


def generate_secret() -> str:
    return secrets.token_urlsafe(32)


def sign_payload(secret: str, body: bytes, timestamp: str) -> str:
    """HMAC-SHA256 over ``timestamp.body``.

    The timestamp is inside the signed material so a captured delivery cannot
    be replayed later against a receiver that checks freshness.
    """
    message = f"{timestamp}.".encode() + body
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, body: bytes, timestamp: str, signature: str) -> bool:
    """Reference verifier — mirrors what a receiver should implement."""
    return hmac.compare_digest(sign_payload(secret, body, timestamp), signature)


class WebhookService:
    """Registration, dispatch and delivery."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()

    # ------------------------------------------------------------ management
    async def create(
        self,
        *,
        name: str,
        url: str,
        events: list[str],
        created_by: User | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[Webhook, str]:
        """Create a webhook. Returns the row and the plaintext secret.

        The secret is shown once. It is stored in the clear because it must be
        used to *generate* signatures — hashing it would make signing
        impossible — but it is never returned again by the API.
        """
        # Rejected at registration so the operator finds out now rather than
        # from a delivery-log entry later. Re-checked at delivery too, because
        # DNS can change underneath a stored URL.
        check_outbound_url(url, settings=self.settings)

        secret = generate_secret()
        webhook = Webhook(
            name=name,
            url=url,
            secret=secret,
            events=events,
            headers=headers or {},
            timeout_seconds=self.settings.webhook_timeout_seconds,
            created_by_id=created_by.id if created_by else None,
        )
        self.session.add(webhook)
        await self.session.flush()
        return webhook, secret

    async def subscribers_for(self, event: str) -> list[Webhook]:
        """Enabled webhooks subscribed to ``event`` (or to everything)."""
        result = await self.session.execute(
            sa.select(Webhook).where(Webhook.enabled.is_(True), Webhook.deleted_at.is_(None))
        )
        return [
            hook
            for hook in result.unique().scalars().all()
            if "*" in hook.events or event in hook.events
        ]

    # -------------------------------------------------------------- dispatch
    async def dispatch(
        self,
        event: str,
        data: dict[str, Any],
        *,
        requested_by_id: uuid.UUID | None = None,
        request_id: str | None = None,
    ) -> int:
        """Queue delivery of ``event`` to every subscriber.

        Never raises: a webhook failure must not fail the domain operation that
        produced the event.
        """
        if not self.settings.webhooks_enabled:
            return 0

        try:
            subscribers = await self.subscribers_for(event)
        except Exception as exc:  # noqa: BLE001 — dispatch is best-effort
            logger.warning("webhook_dispatch_lookup_failed", webhook_event=event, error=str(exc))
            return 0

        if not subscribers:
            return 0

        from app.services.jobs import enqueue  # noqa: PLC0415 — avoids a cycle

        payload = {
            "event": event,
            "delivered_at": utcnow().isoformat(),
            "data": data,
        }
        queued = 0
        for hook in subscribers:
            job = await enqueue(
                self.session,
                "webhook.deliver",
                {"webhook_id": str(hook.id), "event": event, "payload": payload},
                max_attempts=hook.max_attempts,
                priority=200,  # behind user-facing work
                requested_by_id=requested_by_id,
                request_id=request_id,
            )
            if job is not None:
                queued += 1
        return queued

    # -------------------------------------------------------------- delivery
    async def deliver(
        self, webhook: Webhook, event: str, payload: dict[str, Any], attempt: int
    ) -> bool:
        """Perform one HTTP delivery attempt. Returns success."""
        body = json.dumps(payload, default=str, separators=(",", ":")).encode("utf-8")
        timestamp = str(int(utcnow().timestamp()))

        headers = {
            "Content-Type": "application/json",
            "User-Agent": f"CyberForge/{self.settings.version}",
            EVENT_HEADER: event,
            TIMESTAMP_HEADER: timestamp,
            DELIVERY_HEADER: uuid.uuid4().hex,
            SIGNATURE_HEADER: sign_payload(webhook.secret, body, timestamp),
            **{str(k): str(v) for k, v in (webhook.headers or {}).items()},
        }

        record = WebhookDelivery(
            webhook_id=webhook.id, event=event, payload=payload, attempt=attempt
        )
        started = utcnow()
        succeeded = False

        try:
            # Re-checked at delivery, not only at registration: DNS can change
            # between the two, and a stored webhook outlives its validation.
            # The client is pinned to the address that was checked, so the
            # connection cannot land somewhere else (see net_guard).
            target = check_outbound_url(webhook.url, settings=self.settings)

            async with guarded_client(target, timeout=webhook.timeout_seconds) as client:
                response = await client.post(webhook.url, content=body, headers=headers)
            record.status_code = response.status_code
            record.response_body = response.text[:2000]
            succeeded = 200 <= response.status_code < 300
            if not succeeded:
                record.error = f"Receiver returned HTTP {response.status_code}"
        except BlockedAddressError as exc:
            # Recorded as a failure rather than raised: one poisoned webhook
            # must not abort the job that is delivering to the others.
            record.error = f"Blocked: {exc.detail}"[:1000]
        except Exception as exc:  # noqa: BLE001 — any transport failure is a failure
            record.error = f"{type(exc).__name__}: {exc}"[:1000]

        record.succeeded = succeeded
        record.duration_ms = int((utcnow() - started).total_seconds() * 1000)
        self.session.add(record)

        webhook.last_delivery_at = utcnow()
        webhook.last_status_code = record.status_code

        if succeeded:
            webhook.consecutive_failures = 0
        else:
            webhook.consecutive_failures += 1
            # A permanently dead endpoint would otherwise generate retry work
            # forever, so it is disabled with a recorded reason.
            if webhook.consecutive_failures >= self.settings.webhook_failure_threshold:
                webhook.enabled = False
                webhook.disabled_reason = (
                    f"Auto-disabled after {webhook.consecutive_failures} consecutive failures. "
                    f"Last error: {record.error}"
                )
                logger.warning(
                    "webhook_auto_disabled",
                    webhook_id=str(webhook.id),
                    failures=webhook.consecutive_failures,
                )

        await self.session.flush()
        return succeeded

    async def test(self, webhook: Webhook) -> bool:
        """Send a synthetic event so a subscriber can verify their receiver."""
        return await self.deliver(
            webhook,
            "webhook.test",
            {
                "event": "webhook.test",
                "delivered_at": utcnow().isoformat(),
                "data": {"message": "This is a test delivery from CyberForge."},
            },
            attempt=1,
        )

    async def purge_old_deliveries(self, *, days: int) -> int:
        cutoff = utcnow() - timedelta(days=days)
        result = await self.session.execute(
            sa.delete(WebhookDelivery).where(WebhookDelivery.created_at < cutoff)
        )
        return int(getattr(result, "rowcount", 0) or 0)
