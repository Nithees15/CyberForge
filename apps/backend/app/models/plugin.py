# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Plugin registry.

A row here is the *installed* record for a plugin discovered on disk under
``CYBERFORGE_PLUGINS_DIR``. The manifest is cached in the database so the plugin
list renders without touching the filesystem, and so a plugin whose files have
gone missing is reported as an error rather than silently disappearing.

Loading is opt-in per plugin via ``enabled`` (ADR-0013).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    Base,
    JSONVariant,
    MetadataMixin,
    SoftDeleteMixin,
    TimestampMixin,
    TimestampTZ,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import PluginStatus


class Plugin(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """An installed plugin."""

    __tablename__ = "plugins"
    __table_args__ = (sa.Index("ix_plugins_status_enabled", "status", "enabled"),)

    slug: Mapped[str] = mapped_column(sa.String(160), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    version: Mapped[str] = mapped_column(sa.String(32), nullable=False, default="0.1.0")
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    author: Mapped[str | None] = mapped_column(sa.String(160), nullable=True)
    homepage: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    license: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    icon: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)

    status: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default=PluginStatus.INSTALLED.value, index=True
    )
    enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false(), index=True
    )

    #: Absolute path of the plugin directory, always inside ``PLUGINS_DIR``.
    install_path: Mapped[str] = mapped_column(sa.String(1000), nullable=False)
    #: Full validated manifest, cached from ``cyberforge.plugin.json``.
    manifest: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    #: Declared capabilities, denormalised from the manifest for cheap filtering.
    capabilities: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    #: Plugin-owned settings edited through the UI.
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    #: Plugin API version the manifest targets; mismatches mark it INCOMPATIBLE.
    api_version: Mapped[str] = mapped_column(sa.String(16), nullable=False, default="1.0")
    checksum: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)

    installed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    last_loaded_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    load_error: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    load_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )

    #: Marketplace bookkeeping (local-only in v1 — no remote repository).
    source: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default="local", server_default="local"
    )
    available_version: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)

    @property
    def has_update(self) -> bool:
        return bool(self.available_version) and self.available_version != self.version

    @property
    def is_active(self) -> bool:
        return self.enabled and self.status == PluginStatus.ACTIVE.value
