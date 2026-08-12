# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""System-level models: settings and optional resource history."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JSONVariant, TimestampMixin, TimestampTZ, UUIDPrimaryKeyMixin


class SystemSetting(Base, TimestampMixin):
    """Runtime-editable configuration.

    Distinct from environment configuration: these are values an administrator
    changes from the UI (retention windows, feature toggles, banner text).
    Environment variables remain the source of truth for anything needed
    *before* the database is reachable.
    """

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(sa.String(120), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    description: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    category: Mapped[str] = mapped_column(
        sa.String(48), nullable=False, default="general", server_default="general", index=True
    )
    #: Public settings are readable by any authenticated user; others need
    #: ``system:manage``.
    is_public: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ResourceSample(Base, UUIDPrimaryKeyMixin):
    """A recorded host-resource observation.

    Only written when ``CYBERFORGE_RESOURCE_HISTORY_ENABLED`` is true (ADR-0009).
    Deliberately narrow and index-light: this table is append-heavy and is
    trimmed by retention, so extra indexes would cost more than they return.
    """

    __tablename__ = "resource_samples"
    __table_args__ = (sa.Index("ix_resource_samples_captured", "captured_at"),)

    captured_at: Mapped[datetime] = mapped_column(
        TimestampTZ, nullable=False, server_default=sa.func.now()
    )

    cpu_percent: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0)
    cpu_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    load_average_1m: Mapped[float | None] = mapped_column(sa.Float, nullable=True)

    memory_total_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0)
    memory_used_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0)
    memory_percent: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0)

    swap_used_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0)

    disk_total_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0)
    disk_used_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0)
    disk_percent: Mapped[float] = mapped_column(sa.Float, nullable=False, default=0.0)

    process_rss_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0)

    containers_running: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    containers_total: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    labs_running: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)

    #: Per-disk and per-interface detail, kept as JSON to avoid a wide table.
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
