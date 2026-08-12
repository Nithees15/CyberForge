# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Object-storage bookkeeping.

Every artefact CyberForge writes to MinIO (or the filesystem fallback) gets a
row here. The row is the source of truth for *ownership, classification and
lifecycle*; the bucket holds the bytes. Keeping the index in PostgreSQL means
listing, filtering and quota accounting never require an S3 LIST.
"""

from __future__ import annotations

import uuid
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
from app.models.enums import StorageKind


class StorageObject(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """An object in the CyberForge object store."""

    __tablename__ = "storage_objects"
    __table_args__ = (
        sa.Index("ix_storage_objects_kind_created", "kind", "created_at"),
        sa.Index("ix_storage_objects_owner_kind", "owner_id", "kind"),
        sa.UniqueConstraint("bucket", "object_key", name="bucket_object_key"),
        sa.CheckConstraint("size_bytes >= 0", name="size_non_negative"),
    )

    bucket: Mapped[str] = mapped_column(sa.String(120), nullable=False, default="cyberforge")
    object_key: Mapped[str] = mapped_column(sa.String(700), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(sa.String(400), nullable=False)

    kind: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default=StorageKind.UPLOAD.value, index=True
    )
    content_type: Mapped[str] = mapped_column(
        sa.String(160), nullable=False, default="application/octet-stream"
    )
    size_bytes: Mapped[int] = mapped_column(
        sa.BigInteger, nullable=False, default=0, server_default="0"
    )
    checksum_sha256: Mapped[str | None] = mapped_column(sa.String(64), nullable=True, index=True)

    #: Which storage backend actually holds the bytes (``s3`` | ``filesystem``).
    backend: Mapped[str] = mapped_column(sa.String(24), nullable=False, default="s3")

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    lab_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="CASCADE"), nullable=True, index=True
    )

    #: Optional retention marker; a future janitor task prunes expired objects.
    expires_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True, index=True)
    last_accessed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    download_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )

    attributes: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    @property
    def size_human(self) -> str:
        size = float(self.size_bytes)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if size < 1024 or unit == "TB":
                return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
            size /= 1024
        return f"{size:.1f} TB"
