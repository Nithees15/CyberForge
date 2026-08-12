# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Reporting schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field, model_validator

from app.models.enums import ReportFormat, ReportKind, ReportStatus
from app.schemas.common import SchemaBase, StrictSchemaBase


class ReportCreateRequest(StrictSchemaBase):
    kind: ReportKind = ReportKind.LAB_SUMMARY
    format: ReportFormat = ReportFormat.MARKDOWN
    title: str | None = Field(default=None, max_length=300)
    lab_id: str | None = Field(default=None, description="Required for lab-scoped report kinds.")
    #: Window for time-ranged reports (audit trail, resource usage).
    since: datetime | None = None
    until: datetime | None = None
    include_logs: bool = False
    include_snapshots: bool = True
    include_resources: bool = True
    include_events: bool = True
    #: Persist the artefact to object storage in addition to returning it.
    store: bool = True

    @model_validator(mode="after")
    def _validate_scope(self) -> ReportCreateRequest:
        lab_scoped = {ReportKind.LAB_SUMMARY}
        if self.kind in lab_scoped and not self.lab_id:
            raise ValueError(f"'{self.kind.value}' reports require a lab_id")
        if self.since and self.until and self.since >= self.until:
            raise ValueError("'since' must be earlier than 'until'")
        return self


class ReportResponse(SchemaBase):
    id: str
    title: str
    kind: str
    format: str
    status: ReportStatus
    status_message: str | None = None
    lab_id: str | None = None
    generated_by_id: str | None = None
    storage_object_id: str | None = None
    size_bytes: int = 0
    summary: dict[str, Any] = Field(default_factory=dict)
    has_inline_preview: bool = False
    generated_at: datetime | None = None
    duration_ms: int | None = None
    created_at: datetime


class ReportDetailResponse(ReportResponse):
    parameters: dict[str, Any] = Field(default_factory=dict)
    #: Present when the artefact was small enough to inline.
    rendered: str | None = None


class ReportSectionSchema(SchemaBase):
    """One section of the intermediate document model (ADR-0019).

    Renderers consume this; they never touch domain objects directly, which is
    what keeps the three output formats from drifting apart.
    """

    id: str
    title: str
    level: int = Field(default=2, ge=1, le=6)
    body: str | None = None
    #: Tabular data as ``{"headers": [...], "rows": [[...], ...]}``.
    table: dict[str, Any] | None = None
    #: Flat key/value facts rendered as a definition list.
    facts: dict[str, Any] = Field(default_factory=dict)
    items: list[str] = Field(default_factory=list)
    subsections: list[ReportSectionSchema] = Field(default_factory=list)


class ReportDocumentSchema(SchemaBase):
    """The full intermediate document, also the shape of a JSON-format report."""

    title: str
    subtitle: str | None = None
    kind: str
    generated_at: datetime
    generated_by: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    sections: list[ReportSectionSchema] = Field(default_factory=list)


ReportSectionSchema.model_rebuild()
