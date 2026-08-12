# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Generated reports.

A report row records the *request* and its outcome. The rendered artefact lives
in object storage and is linked through ``storage_object_id``; small reports are
additionally inlined in ``rendered`` so the UI can preview them without a
round-trip to MinIO.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    JSONVariant,
    MetadataMixin,
    SoftDeleteMixin,
    TimestampMixin,
    TimestampTZ,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import ReportFormat, ReportKind, ReportStatus

if TYPE_CHECKING:
    from app.models.lab import Lab

#: Reports larger than this are stored only in object storage.
INLINE_PREVIEW_LIMIT_BYTES = 256 * 1024


class Report(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """A generated report in Markdown, HTML or JSON (ADR-0019)."""

    __tablename__ = "reports"
    __table_args__ = (
        sa.Index("ix_reports_kind_created", "kind", "created_at"),
        sa.Index("ix_reports_generated_by", "generated_by_id", "created_at"),
    )

    title: Mapped[str] = mapped_column(sa.String(300), nullable=False)
    kind: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default=ReportKind.LAB_SUMMARY.value, index=True
    )
    format: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default=ReportFormat.MARKDOWN.value, index=True
    )
    status: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default=ReportStatus.PENDING.value, index=True
    )
    status_message: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)

    lab_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    generated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    storage_object_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("storage_objects.id", ondelete="SET NULL"), nullable=True
    )

    #: The request parameters, so a report can be regenerated identically.
    parameters: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    #: Headline figures surfaced in report lists without opening the artefact.
    summary: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    #: Inline copy for preview; NULL when the artefact exceeded the limit.
    rendered: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    size_bytes: Mapped[int] = mapped_column(
        sa.BigInteger, nullable=False, default=0, server_default="0"
    )
    generated_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    lab: Mapped[Lab | None] = relationship(back_populates="reports")

    @property
    def has_inline_preview(self) -> bool:
        return self.rendered is not None
