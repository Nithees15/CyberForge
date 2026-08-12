# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""User-facing notifications."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, JSONVariant, TimestampMixin, TimestampTZ, UUIDPrimaryKeyMixin, utcnow
from app.models.enums import NotificationCategory, NotificationLevel

if TYPE_CHECKING:
    from app.models.user import User


class Notification(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A message for one user, or a broadcast when ``user_id`` is NULL.

    Notifications are hard-deleted (ADR-0016): there is nothing to recover, and
    keeping tombstones would make the unread badge query more expensive for no
    benefit.
    """

    __tablename__ = "notifications"
    __table_args__ = (
        sa.Index("ix_notifications_user_read", "user_id", "read_at"),
        sa.Index("ix_notifications_created", "created_at"),
    )

    #: ``None`` broadcasts to every user.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )

    level: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default=NotificationLevel.INFO.value, index=True
    )
    category: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default=NotificationCategory.SYSTEM.value, index=True
    )

    title: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    body: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    #: Relative SPA route the notification links to, e.g. ``/labs/<id>``.
    action_url: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    action_label: Mapped[str | None] = mapped_column(sa.String(80), nullable=True)

    read_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: Collapses duplicates: repeated events reuse a key and bump ``occurrences``.
    dedupe_key: Mapped[str | None] = mapped_column(sa.String(160), nullable=True, index=True)
    occurrences: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=1, server_default="1"
    )

    context: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    user: Mapped[User | None] = relationship(back_populates="notifications")

    @property
    def is_read(self) -> bool:
        return self.read_at is not None

    def mark_read(self) -> None:
        if self.read_at is None:
            self.read_at = utcnow()
