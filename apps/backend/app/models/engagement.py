# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Penetration-testing domain: engagements, findings and evidence.

This is what separates a *lab platform* from a *pen-testing platform*. A lab
gives you somewhere to work; an engagement gives that work structure: a scope, a
timeline, findings with severity, evidence, and a report at the end.

Findings deliberately mirror the shape of a real assessment report (title,
severity, CVSS vector, affected asset, reproduction, impact, remediation,
references) so the generated report is usable as a deliverable rather than a
summary of clicks.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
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

if TYPE_CHECKING:
    from app.models.storage import StorageObject


class Engagement(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """A scoped body of testing work.

    Maps onto how assessments are actually run: a named engagement, a client, a
    defined scope, a window, and a set of findings that become the report.
    """

    __tablename__ = "engagements"
    __table_args__ = (
        sa.Index("ix_engagements_status_created", "status", "created_at"),
        sa.Index("ix_engagements_owner", "owner_id", "status"),
    )

    slug: Mapped[str] = mapped_column(sa.String(160), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False, index=True)
    client_name: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    #: draft | scoping | active | reporting | complete | cancelled
    status: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default="draft", server_default="draft", index=True
    )
    #: black_box | grey_box | white_box
    methodology: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default="grey_box", server_default="grey_box"
    )
    #: web | network | mobile | cloud | physical | social | red_team | internal
    kind: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default="web", server_default="web", index=True
    )

    #: In-scope and explicitly out-of-scope targets. Recording exclusions
    #: matters as much as inclusions in a real engagement.
    scope_in: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    scope_out: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    rules_of_engagement: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    starts_on: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(sa.Date, nullable=True)

    owner_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    team_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("teams.id", ondelete="SET NULL"), nullable=True, index=True
    )

    findings: Mapped[list[Finding]] = relationship(
        back_populates="engagement", cascade="all, delete-orphan", lazy="noload"
    )
    targets: Mapped[list[Target]] = relationship(
        back_populates="engagement", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def is_open(self) -> bool:
        return self.status in {"draft", "scoping", "active", "reporting"}


class Target(Base, UUIDPrimaryKeyMixin, TimestampMixin, MetadataMixin):
    """An asset in scope for an engagement."""

    __tablename__ = "targets"
    __table_args__ = (sa.UniqueConstraint("engagement_id", "identifier", name="target_identifier"),)

    engagement_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: Hostname, URL, CIDR or free-form asset reference.
    identifier: Mapped[str] = mapped_column(sa.String(400), nullable=False)
    #: host | url | network | application | api | cloud_resource | device
    kind: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default="host", server_default="host"
    )
    description: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    #: critical | high | medium | low — business criticality, not risk.
    criticality: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="medium", server_default="medium"
    )
    #: Link a target to the lab that emulates it, so findings are reproducible.
    lab_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="SET NULL"), nullable=True
    )
    in_scope: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true()
    )

    engagement: Mapped[Engagement] = relationship(back_populates="targets")


class Finding(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """A discovered weakness.

    Severity is stored *and* derived: ``cvss_score`` is authoritative when a
    vector is supplied, but ``severity`` is kept as a separate column so
    findings without a CVSS vector (process issues, informational notes) still
    sort and filter correctly.
    """

    __tablename__ = "findings"
    __table_args__ = (
        sa.Index("ix_findings_engagement_severity", "engagement_id", "severity"),
        sa.Index("ix_findings_status_created", "status", "created_at"),
        sa.CheckConstraint(
            "cvss_score IS NULL OR (cvss_score >= 0 AND cvss_score <= 10)",
            name="cvss_score_range",
        ),
    )

    engagement_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("engagements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("targets.id", ondelete="SET NULL"), nullable=True
    )
    lab_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="SET NULL"), nullable=True, index=True
    )

    #: Sequential per engagement (F-001, F-002) — what a report references.
    reference: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    title: Mapped[str] = mapped_column(sa.String(300), nullable=False)

    #: critical | high | medium | low | info
    severity: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="medium", server_default="medium", index=True
    )
    cvss_vector: Mapped[str | None] = mapped_column(sa.String(160), nullable=True)
    cvss_score: Mapped[float | None] = mapped_column(sa.Float, nullable=True)

    #: open | confirmed | remediated | accepted_risk | false_positive | duplicate
    status: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default="open", server_default="open", index=True
    )

    summary: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    #: Step-by-step reproduction — the part that makes a finding actionable.
    reproduction: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    impact: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    remediation: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    #: External taxonomy references: CWE, OWASP, CVE, vendor advisories.
    cwe_ids: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    cve_ids: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    owasp_categories: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    references: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    affected_components: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )

    discovered_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    discovered_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    remediated_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    #: Verification that a fix actually works — a distinct step from remediation.
    retested_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    retest_result: Mapped[str | None] = mapped_column(sa.String(24), nullable=True)

    engagement: Mapped[Engagement] = relationship(back_populates="findings")
    evidence: Mapped[list[Evidence]] = relationship(
        back_populates="finding", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def is_open(self) -> bool:
        return self.status in {"open", "confirmed"}


class Evidence(Base, UUIDPrimaryKeyMixin, TimestampMixin, MetadataMixin):
    """Proof attached to a finding.

    Either an uploaded artefact (screenshot, pcap, log) referenced through
    object storage, or inline text (a request/response pair, a command
    transcript). Both are common; forcing one shape would make the other
    awkward.
    """

    __tablename__ = "evidence"
    __table_args__ = (sa.Index("ix_evidence_finding_position", "finding_id", "position"),)

    finding_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("findings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: screenshot | pcap | log | request_response | command_output | file | note
    kind: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default="note", server_default="note"
    )
    caption: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    #: Inline evidence. Rendered as a code block in reports.
    content: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    content_language: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)

    storage_object_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("storage_objects.id", ondelete="SET NULL"), nullable=True
    )
    position: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")

    collected_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    #: Chain-of-custody: hash the artefact so tampering is detectable.
    checksum_sha256: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)

    finding: Mapped[Finding] = relationship(back_populates="evidence")
    storage_object: Mapped[StorageObject | None] = relationship(lazy="noload")


class FindingTemplate(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """A reusable finding.

    The same weaknesses recur across engagements. Templating the boilerplate
    (description, impact, remediation, CWE, CVSS) leaves the tester to write
    only what is specific to this instance.
    """

    __tablename__ = "finding_templates"

    slug: Mapped[str] = mapped_column(sa.String(160), nullable=False, unique=True, index=True)
    title: Mapped[str] = mapped_column(sa.String(300), nullable=False)
    severity: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="medium", server_default="medium"
    )
    cvss_vector: Mapped[str | None] = mapped_column(sa.String(160), nullable=True)
    category: Mapped[str] = mapped_column(
        sa.String(48), nullable=False, default="web", server_default="web", index=True
    )

    summary: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    impact: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    remediation: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    cwe_ids: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    owasp_categories: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    references: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )

    is_builtin: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false(), index=True
    )
    usage_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )
    extra_fields: Mapped[dict[str, Any]] = mapped_column(
        "extra_fields", JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
