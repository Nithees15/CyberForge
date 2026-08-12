# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Audit trail and the human-readable activity feed.

Two distinct concerns, deliberately separate tables:

* :class:`AuditLog` — append-only security record. Never soft-deleted, never
  updated, retained for compliance. Denormalised actor fields survive user
  deletion.
* :class:`Activity` — the dashboard's "Recent activity" feed. Presentation-
  oriented, prunable, safe to lose.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONVariant, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import AuditResult


class AuditLog(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Immutable record of a security-relevant action (ADR-0017).

    Actor identity is stored both as a nullable FK *and* as denormalised text so
    the trail remains meaningful after the account is removed.
    """

    __tablename__ = "audit_logs"
    __table_args__ = (
        sa.Index("ix_audit_logs_actor_created", "actor_id", "created_at"),
        sa.Index("ix_audit_logs_action_created", "action", "created_at"),
        sa.Index("ix_audit_logs_resource", "resource_type", "resource_id"),
    )

    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_username: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)

    action: Mapped[str] = mapped_column(sa.String(80), nullable=False, index=True)
    result: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default=AuditResult.SUCCESS.value, index=True
    )

    resource_type: Mapped[str | None] = mapped_column(sa.String(48), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    resource_label: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)

    message: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)

    ip_address: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(sa.String(400), nullable=True)
    request_id: Mapped[str | None] = mapped_column(sa.String(64), nullable=True, index=True)

    #: Domain-specific context (before/after values, snapshot ids, ...).
    context: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    # -- tamper evidence ------------------------------------------------------
    #: Monotonic position in the chain. Assigned at write time.
    sequence: Mapped[int | None] = mapped_column(sa.BigInteger, nullable=True, index=True)
    #: SHA-256 over this entry's canonical fields *plus the previous entry's
    #: hash*. Editing or deleting any row breaks every hash after it, so
    #: tampering is detectable even by someone with database write access.
    #: This does not *prevent* tampering — for that the chain head must be
    #: replicated somewhere the attacker does not control.
    entry_hash: Mapped[str | None] = mapped_column(sa.String(64), nullable=True, index=True)
    previous_hash: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)


class Activity(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A presentation-layer event for the dashboard feed."""

    __tablename__ = "activities"
    __table_args__ = (
        sa.Index("ix_activities_created_desc", "created_at"),
        sa.Index("ix_activities_object", "object_type", "object_id"),
    )

    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_label: Mapped[str | None] = mapped_column(sa.String(120), nullable=True)

    #: Past-tense verb phrase, e.g. ``"started"``.
    verb: Mapped[str] = mapped_column(sa.String(48), nullable=False, index=True)
    object_type: Mapped[str | None] = mapped_column(sa.String(48), nullable=True)
    object_id: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    object_label: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)

    #: Fully rendered sentence, e.g. ``"admin started lab 'DVWA Playground'"``.
    summary: Mapped[str] = mapped_column(sa.String(500), nullable=False)
    icon: Mapped[str | None] = mapped_column(sa.String(48), nullable=True)
    severity: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="info", server_default="info"
    )

    context: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
