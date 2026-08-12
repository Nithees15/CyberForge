# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Audit trail, activity feed and notification services.

Audit entries are written explicitly by the service that performs the mutation,
inside the same transaction (ADR-0017). If the mutation rolls back, so does its
audit record — there is no window where the trail claims something happened that
did not.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.audit import Activity, AuditLog
from app.models.enums import AuditAction, AuditResult, NotificationCategory, NotificationLevel
from app.models.notification import Notification
from app.models.user import User
from app.repositories.audit import ActivityRepository, AuditLogRepository
from app.repositories.infrastructure import NotificationRepository
from app.services import events

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Ambient request information attached to audit records.

    Populated by ``app.api.deps.get_request_context`` so services never touch
    the ``Request`` object directly.
    """

    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None

    @classmethod
    def empty(cls) -> RequestContext:
        return cls()


#: Fields covered by the tamper-evidence hash. Deliberately the *semantic*
#: fields — changing an actor, an action or a result must break the chain.
_CHAINED_FIELDS = (
    "actor_username",
    "action",
    "result",
    "resource_type",
    "resource_id",
    "message",
    "ip_address",
)

#: Advisory-lock key guarding audit sequence allocation. Arbitrary but fixed —
#: the ASCII bytes of "CFAU" — and namespaced only by being distinct from any
#: other advisory lock this application takes.
_CHAIN_LOCK_KEY = 0x43464155


def compute_entry_hash(entry: AuditLog, previous_hash: str | None) -> str:
    """Hash an entry together with its predecessor's hash.

    Linking each entry to the one before it means editing or deleting any row
    invalidates every hash after it. That makes tampering *detectable*; it does
    not make it impossible. For that, the chain head must be replicated
    somewhere the attacker cannot reach — see docs/SECURITY.md.
    """
    parts = [previous_hash or "genesis", str(entry.sequence or 0)]
    parts.extend(str(getattr(entry, field, "") or "") for field in _CHAINED_FIELDS)
    parts.append(entry.created_at.isoformat() if entry.created_at else "")
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


class AuditService:
    """Writes the append-only security trail."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.repo = AuditLogRepository(session)

    async def _lock_chain(self) -> None:
        """Serialise sequence allocation across overlapping transactions.

        Reading the head with a plain ``SELECT`` takes no lock. Under
        ``READ COMMITTED`` two overlapping writers therefore both saw sequence
        *N* and both wrote *N + 1*, forking the chain — and ``verify_chain``
        then reported "this entry or one before it has been modified or
        removed". A **false tamper alarm under ordinary concurrent load** is the
        worst possible failure for an integrity signal: it trains the operator
        to ignore the one alert that is supposed to mean something. A live trial
        produced 13 collisions in under a minute.

        A transaction-scoped advisory lock is released automatically on commit
        or rollback, so a crash cannot strand it. SQLite (the test database) has
        no advisory locks and no concurrent writers to guard against.
        """
        bind = self.session.bind
        if bind is None or bind.dialect.name != "postgresql":
            return
        await self.session.execute(sa.select(sa.func.pg_advisory_xact_lock(_CHAIN_LOCK_KEY)))

    async def _chain(self, entry: AuditLog) -> None:
        """Assign this entry's sequence number and hash.

        Reads the current head inside the same transaction, under the advisory
        lock taken by :meth:`_lock_chain` so no other writer can read the same
        head and allocate the same number.
        """
        if not self.settings.audit_hash_chain_enabled:
            return

        await self._lock_chain()

        result = await self.session.execute(
            sa.select(AuditLog.sequence, AuditLog.entry_hash)
            .where(AuditLog.sequence.is_not(None))
            .order_by(AuditLog.sequence.desc())
            .limit(1)
        )
        head = result.first()
        entry.sequence = (int(head[0]) + 1) if head and head[0] is not None else 1
        entry.previous_hash = head[1] if head else None
        if entry.created_at is None:
            entry.created_at = utcnow()
        entry.entry_hash = compute_entry_hash(entry, entry.previous_hash)

    async def verify_chain(self, *, limit: int = 10_000) -> dict[str, Any]:
        """Recompute the chain and report the first break, if any."""
        result = await self.session.execute(
            sa.select(AuditLog)
            .where(AuditLog.sequence.is_not(None))
            .order_by(AuditLog.sequence)
            .limit(limit)
        )
        entries = list(result.unique().scalars().all())

        # A duplicated sequence is a *fork*, not an edit — two writers allocated
        # the same number. Reporting it as "modified or removed" would accuse an
        # operator of tampering over what is really a concurrency defect, so it
        # is named for what it is. Allocation now takes an advisory lock, so
        # this should only ever describe entries written before that fix.
        duplicates = sorted(
            sequence
            for sequence, count in Counter(e.sequence for e in entries).items()
            if count > 1 and sequence is not None
        )
        if duplicates:
            return {
                "valid": False,
                "checked": len(entries),
                "broken_at_sequence": duplicates[0],
                "broken_entry_id": None,
                "detail": (
                    f"{len(duplicates)} sequence number(s) were allocated more than once, "
                    "starting at "
                    f"{duplicates[0]}. Concurrent writers forked the chain; this is not "
                    "evidence of tampering. Entries after the first fork cannot be verified."
                ),
            }

        previous: str | None = None
        for entry in entries:
            expected = compute_entry_hash(entry, previous)
            if entry.entry_hash != expected:
                return {
                    "valid": False,
                    "checked": len(entries),
                    "broken_at_sequence": entry.sequence,
                    "broken_entry_id": str(entry.id),
                    "detail": (
                        "The recomputed hash does not match the stored hash. This entry "
                        "or one before it has been modified or removed."
                    ),
                }
            previous = entry.entry_hash

        return {
            "valid": True,
            "checked": len(entries),
            "head_sequence": entries[-1].sequence if entries else 0,
            "head_hash": previous,
            "detail": "Every checked entry hashes correctly against its predecessor.",
        }

    async def chain_head(self) -> dict[str, Any]:
        """The current tip of the audit chain.

        Cheap by design — one indexed row — so it can be emitted on a schedule
        without scanning the table the way `verify_chain` does.
        """
        result = await self.session.execute(
            sa.select(AuditLog)
            .where(AuditLog.sequence.is_not(None))
            .order_by(AuditLog.sequence.desc())
            .limit(1)
        )
        head = result.unique().scalar_one_or_none()
        if head is None:
            return {"sequence": 0, "entry_hash": None, "recorded_at": None}
        return {
            "sequence": head.sequence,
            "entry_hash": head.entry_hash,
            "recorded_at": head.created_at,
        }

    async def anchor_chain(self) -> dict[str, Any]:
        """Publish the chain head somewhere the database cannot rewrite.

        Chaining alone proves internal consistency. An attacker who can write to
        the database can rebuild the chain end to end and leave it consistent —
        what they cannot do is reach back and change a hash an operator already
        shipped to their log store or received on a webhook. That external copy
        is what turns detection into evidence.

        Emitted at `warning` so it survives log levels that drop `info`.
        """
        head = await self.chain_head()
        logger.warning(
            "audit_chain_anchor",
            sequence=head["sequence"],
            entry_hash=head["entry_hash"],
            hint="Retain this off-host; compare it against a later verification.",
        )
        return head

    async def record(
        self,
        action: AuditAction | str,
        *,
        actor: User | None = None,
        result: AuditResult = AuditResult.SUCCESS,
        resource_type: str | None = None,
        resource_id: Any = None,
        resource_label: str | None = None,
        message: str | None = None,
        context: dict[str, Any] | None = None,
        request: RequestContext | None = None,
    ) -> AuditLog:
        """Append one audit entry.

        Actor identity is denormalised so the record stays meaningful after the
        user row is deleted.
        """
        request = request or RequestContext.empty()
        entry = AuditLog(
            actor_id=actor.id if actor else None,
            actor_username=actor.username if actor else None,
            actor_role=actor.role if actor else None,
            action=str(action),
            result=result.value if isinstance(result, AuditResult) else str(result),
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id is not None else None,
            resource_label=resource_label,
            message=message,
            ip_address=request.ip_address,
            user_agent=(request.user_agent or "")[:400] or None,
            request_id=request.request_id,
            context=context or {},
        )
        await self._chain(entry)
        self.session.add(entry)
        await self.session.flush()

        logger.info(
            "audit",
            action=str(action),
            result=entry.result,
            actor=entry.actor_username,
            resource=f"{resource_type}:{resource_id}" if resource_type else None,
        )
        return entry

    async def record_denied(
        self,
        action: AuditAction | str,
        *,
        actor: User | None,
        reason: str,
        resource_type: str | None = None,
        resource_id: Any = None,
        request: RequestContext | None = None,
    ) -> AuditLog:
        """Record an authorisation denial — the most security-relevant event type."""
        return await self.record(
            action,
            actor=actor,
            result=AuditResult.DENIED,
            resource_type=resource_type,
            resource_id=resource_id,
            message=reason,
            request=request,
        )

    async def stats(self) -> dict[str, Any]:
        since = utcnow() - timedelta(hours=24)
        return {
            "total_last_24h": await self.repo.count_since(since),
            "failures_last_24h": await self.repo.count_since(
                since, result=AuditResult.FAILURE.value
            ),
            "denied_last_24h": await self.repo.count_since(since, result=AuditResult.DENIED.value),
            "top_actions": [
                {"action": action, "count": count}
                for action, count in await self.repo.top_actions(since=since)
            ],
        }


class ActivityService:
    """Writes the dashboard's human-readable feed.

    Separate from the audit trail: this is presentation data and may be pruned.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ActivityRepository(session)

    async def record(
        self,
        verb: str,
        summary: str,
        *,
        actor: User | None = None,
        object_type: str | None = None,
        object_id: Any = None,
        object_label: str | None = None,
        icon: str | None = None,
        severity: str = "info",
        context: dict[str, Any] | None = None,
    ) -> Activity:
        activity = Activity(
            actor_id=actor.id if actor else None,
            actor_label=actor.display_name if actor else "system",
            verb=verb,
            object_type=object_type,
            object_id=str(object_id) if object_id is not None else None,
            object_label=object_label,
            summary=summary[:500],
            icon=icon,
            severity=severity,
            context=context or {},
        )
        self.session.add(activity)
        await self.session.flush()
        return activity

    async def feed(self, *, limit: int = 20) -> list[Activity]:
        return await self.repo.feed(limit=limit)


class NotificationService:
    """Creates and reads user notifications, with duplicate collapsing."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = NotificationRepository(session)

    async def notify(
        self,
        title: str,
        *,
        body: str | None = None,
        user_id: uuid.UUID | None = None,
        level: NotificationLevel = NotificationLevel.INFO,
        category: NotificationCategory = NotificationCategory.SYSTEM,
        action_url: str | None = None,
        action_label: str | None = None,
        dedupe_key: str | None = None,
        dedupe_window_minutes: int = 60,
        context: dict[str, Any] | None = None,
    ) -> Notification:
        """Create a notification, or bump an existing one within the dedupe window.

        Collapsing matters for resource alerts: a disk-space warning evaluated
        on every dashboard load would otherwise produce hundreds of rows.
        """
        if dedupe_key:
            existing = await self.repo.find_duplicate(
                dedupe_key, within_minutes=dedupe_window_minutes
            )
            if existing is not None:
                existing.occurrences += 1
                existing.read_at = None  # resurface it
                await self.session.flush()
                return existing

        notification = Notification(
            user_id=user_id,
            level=level.value,
            category=category.value,
            title=title[:200],
            body=body,
            action_url=action_url,
            action_label=action_label,
            dedupe_key=dedupe_key,
            context=context or {},
        )
        self.session.add(notification)
        await self.session.flush()
        return notification

    async def list_for_user(
        self, user_id: uuid.UUID, *, unread_only: bool = False, limit: int = 50
    ) -> list[Notification]:
        return await self.repo.list_for_user(user_id, unread_only=unread_only, limit=limit)

    async def unread_count(self, user_id: uuid.UUID) -> int:
        return await self.repo.unread_count(user_id)

    async def mark_read(self, notification: Notification) -> Notification:
        notification.mark_read()
        await self.session.flush()
        return notification

    async def mark_all_read(self, user_id: uuid.UUID) -> int:
        return await self.repo.mark_all_read(user_id)

    async def delete(self, notification: Notification) -> None:
        # Hard delete: nothing to recover (ADR-0016).
        await self.repo.delete(notification, hard=True)


class EventRecorder:
    """Convenience facade that writes an audit entry, an activity item and an
    optional notification in one call.

    Most domain operations want all three; bundling them keeps service methods
    readable and makes it obvious when one is deliberately omitted.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.audit = AuditService(session)
        self.activity = ActivityService(session)
        self.notifications = NotificationService(session)

    async def emit(
        self,
        *,
        action: AuditAction | str,
        verb: str,
        summary: str,
        actor: User | None = None,
        resource_type: str | None = None,
        resource_id: Any = None,
        resource_label: str | None = None,
        icon: str | None = None,
        severity: str = "info",
        result: AuditResult = AuditResult.SUCCESS,
        context: dict[str, Any] | None = None,
        request: RequestContext | None = None,
        notify_user_id: uuid.UUID | None = None,
        notification_title: str | None = None,
        notification_level: NotificationLevel = NotificationLevel.INFO,
        notification_category: NotificationCategory = NotificationCategory.SYSTEM,
        notification_url: str | None = None,
    ) -> None:
        await self.audit.record(
            action,
            actor=actor,
            result=result,
            resource_type=resource_type,
            resource_id=resource_id,
            resource_label=resource_label,
            message=summary,
            context=context,
            request=request,
        )
        await self.activity.record(
            verb,
            summary,
            actor=actor,
            object_type=resource_type,
            object_id=resource_id,
            object_label=resource_label,
            icon=icon,
            severity=severity,
            context=context,
        )
        if notification_title:
            await self.notifications.notify(
                notification_title,
                body=summary,
                user_id=notify_user_id,
                level=notification_level,
                category=notification_category,
                action_url=notification_url,
            )

        # One call, here, turns the whole platform into an event source. Every
        # lifecycle action already funnels through `emit`, so no other call site
        # needs to know the bus exists (ADR-0055).
        #
        # An **invalidation hint**, never the object: the client refetches
        # through the REST endpoint it was already authorised to call. Nothing
        # can leak through a channel that carries no data.
        #
        # `publish` is synchronous and swallows its own failures by design —
        # observing an operation must never be able to break it.
        events.publish(
            str(action.value if isinstance(action, AuditAction) else action),
            resource_type=resource_type,
            resource_id=resource_id,
            owner_id=actor.id if actor else None,
            lab_id=(context or {}).get("lab_id"),
        )


def since_hours(hours: int) -> datetime:
    return utcnow() - timedelta(hours=hours)
