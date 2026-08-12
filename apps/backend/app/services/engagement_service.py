# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Penetration-testing engagements, findings and evidence.

This is the layer that turns a lab platform into a pen-testing platform: work
gains a scope, findings gain severity and evidence, and the report engine
already built (ADR-0019) produces a deliverable rather than a status summary.

CVSS v3.1 base scores are computed from the vector locally — no lookup service,
consistent with the platform never making outbound calls.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AlreadyExistsError, BadRequestError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.pagination import Page, PageParams
from app.db.base import utcnow
from app.models.engagement import Engagement, Evidence, Finding, FindingTemplate, Target
from app.models.user import User
from app.repositories.base import BaseRepository
from app.schemas.common import slugify
from app.services.audit_service import EventRecorder, RequestContext

logger = get_logger(__name__)

SEVERITIES = ("critical", "high", "medium", "low", "info")
SEVERITY_RANK = {name: index for index, name in enumerate(SEVERITIES)}

# --------------------------------------------------------------------- CVSS

_CVSS_RE = re.compile(
    r"^CVSS:3\.[01]/(AV:[NALP]/AC:[LH]/PR:[NLH]/UI:[NR]/S:[UC]/C:[NLH]/I:[NLH]/A:[NLH])"
)

_AV = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
_AC = {"L": 0.77, "H": 0.44}
_PR_UNCHANGED = {"N": 0.85, "L": 0.62, "H": 0.27}
_PR_CHANGED = {"N": 0.85, "L": 0.68, "H": 0.5}
_UI = {"N": 0.85, "R": 0.62}
_CIA = {"H": 0.56, "L": 0.22, "N": 0.0}


def parse_cvss(vector: str) -> tuple[float, str]:
    """Compute the CVSS v3.1 base score and severity band from a vector.

    Implemented locally rather than via an API because CyberForge makes no
    outbound calls, and the base-score formula is fully specified.
    """
    match = _CVSS_RE.match(vector.strip().upper())
    if not match:
        raise BadRequestError(
            "Invalid CVSS v3.1 vector. Expected e.g. "
            "'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H'",
            code="invalid_cvss_vector",
        )

    metrics = dict(part.split(":", 1) for part in match.group(1).split("/"))
    scope_changed = metrics["S"] == "C"

    impact_base = 1 - (
        (1 - _CIA[metrics["C"]]) * (1 - _CIA[metrics["I"]]) * (1 - _CIA[metrics["A"]])
    )
    if scope_changed:
        impact = 7.52 * (impact_base - 0.029) - 3.25 * (impact_base - 0.02) ** 15
    else:
        impact = 6.42 * impact_base

    if impact <= 0:
        return 0.0, "info"

    privileges = _PR_CHANGED if scope_changed else _PR_UNCHANGED
    exploitability = (
        8.22
        * _AV[metrics["AV"]]
        * _AC[metrics["AC"]]
        * privileges[metrics["PR"]]
        * _UI[metrics["UI"]]
    )

    raw = min((1.08 if scope_changed else 1.0) * (impact + exploitability), 10.0)
    # CVSS rounds *up* to one decimal place, which plain round() does not do.
    score = int(raw * 10 + 0.99999) / 10

    return score, severity_for_score(score)


def severity_for_score(score: float) -> str:
    if score >= 9.0:
        return "critical"
    if score >= 7.0:
        return "high"
    if score >= 4.0:
        return "medium"
    if score > 0.0:
        return "low"
    return "info"


# --------------------------------------------------------------- repositories


class EngagementRepository(BaseRepository[Engagement]):
    model = Engagement
    searchable_fields = ("name", "slug", "client_name", "description")
    sortable_fields = ("name", "status", "created_at", "updated_at", "starts_on")
    default_sort = "-updated_at"


class FindingRepository(BaseRepository[Finding]):
    model = Finding
    searchable_fields = ("title", "reference", "summary", "description")
    sortable_fields = ("reference", "title", "severity", "status", "created_at", "cvss_score")
    default_sort = "-created_at"


class FindingTemplateRepository(BaseRepository[FindingTemplate]):
    model = FindingTemplate
    searchable_fields = ("title", "slug", "summary")
    sortable_fields = ("title", "severity", "category", "usage_count")
    default_sort = "title"


# ------------------------------------------------------------------- service


class EngagementService:
    """Engagement, target, finding and evidence management."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.engagements = EngagementRepository(session)
        self.findings = FindingRepository(session)
        self.templates = FindingTemplateRepository(session)
        self.events = EventRecorder(session)

    # -------------------------------------------------------- engagements
    async def get(self, engagement_id: uuid.UUID) -> Engagement:
        engagement = await self.engagements.get(engagement_id)
        if engagement is None:
            raise NotFoundError("Engagement", engagement_id)
        return engagement

    async def list_engagements(
        self, params: PageParams, *, status: str | None = None, owner_id: uuid.UUID | None = None
    ) -> Page[Engagement]:
        return await self.engagements.paginate(params, status=status, owner_id=owner_id)

    async def create(
        self, payload: dict[str, Any], *, owner: User, request: RequestContext | None = None
    ) -> Engagement:
        slug = slugify(payload.get("slug") or payload["name"])
        if await self.engagements.get_by(slug=slug, include_deleted=True):
            raise AlreadyExistsError("Engagement", "slug", slug)

        engagement = Engagement(
            slug=slug,
            name=payload["name"],
            client_name=payload.get("client_name"),
            description=payload.get("description"),
            kind=payload.get("kind", "web"),
            methodology=payload.get("methodology", "grey_box"),
            scope_in=payload.get("scope_in", []),
            scope_out=payload.get("scope_out", []),
            rules_of_engagement=payload.get("rules_of_engagement"),
            starts_on=payload.get("starts_on"),
            ends_on=payload.get("ends_on"),
            owner_id=owner.id,
            # Initialised explicitly: a freshly constructed object has no loaded
            # collection, so serialising the result would otherwise trigger a
            # lazy load outside the async context.
            targets=[],
        )
        self.session.add(engagement)
        await self.session.flush()

        await self.events.emit(
            action="engagement.created",
            verb="opened an engagement",
            summary=f"{owner.display_name} opened engagement '{engagement.name}'",
            actor=owner,
            resource_type="engagement",
            resource_id=engagement.id,
            resource_label=engagement.name,
            icon="crosshair",
            request=request,
        )
        return engagement

    async def update(
        self, engagement: Engagement, payload: dict[str, Any], *, actor: User
    ) -> Engagement:
        for field, value in payload.items():
            if hasattr(engagement, field):
                setattr(engagement, field, value)
        await self.session.flush()
        return engagement

    async def set_status(
        self,
        engagement: Engagement,
        status: str,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Engagement:
        valid = {"draft", "scoping", "active", "reporting", "complete", "cancelled"}
        if status not in valid:
            raise BadRequestError(f"Unknown engagement status '{status}'")

        # Closing an engagement with unresolved findings is usually a mistake —
        # either they are real and belong in the report, or they should be
        # explicitly triaged first.
        if status == "complete":
            open_count = await self.count_open_findings(engagement.id)
            if open_count:
                raise ConflictError(
                    f"{open_count} finding(s) are still open. Resolve or explicitly "
                    "accept them before completing the engagement.",
                    extra={"open_findings": open_count},
                )

        previous = engagement.status
        engagement.status = status
        await self.session.flush()

        await self.events.emit(
            action="engagement.status_changed",
            verb="changed engagement status",
            summary=f"{actor.display_name} moved '{engagement.name}' from {previous} to {status}",
            actor=actor,
            resource_type="engagement",
            resource_id=engagement.id,
            resource_label=engagement.name,
            icon="crosshair",
            context={"from": previous, "to": status},
            request=request,
        )
        return engagement

    # ------------------------------------------------------------- targets
    async def add_target(self, engagement: Engagement, payload: dict[str, Any]) -> Target:
        existing = await self.session.execute(
            sa.select(Target).where(
                Target.engagement_id == engagement.id,
                Target.identifier == payload["identifier"],
            )
        )
        if existing.unique().scalar_one_or_none() is not None:
            raise AlreadyExistsError("Target", "identifier", payload["identifier"])

        target = Target(engagement_id=engagement.id, **payload)
        self.session.add(target)
        await self.session.flush()
        return target

    async def remove_target(self, engagement: Engagement, target_id: uuid.UUID) -> None:
        target = await self.session.get(Target, target_id)
        if target is None or target.engagement_id != engagement.id:
            raise NotFoundError("Target", target_id)
        await self.session.delete(target)
        await self.session.flush()

    # ------------------------------------------------------------ findings
    async def next_reference(self, engagement_id: uuid.UUID) -> str:
        """Sequential per engagement: F-001, F-002, …"""
        result = await self.session.execute(
            sa.select(sa.func.count())
            .select_from(Finding)
            .where(Finding.engagement_id == engagement_id)
        )
        return f"F-{int(result.scalar_one()) + 1:03d}"

    async def create_finding(
        self,
        engagement: Engagement,
        payload: dict[str, Any],
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Finding:
        data = dict(payload)
        template_id = data.pop("template_id", None)

        # A template supplies boilerplate; explicit fields always win.
        if template_id:
            template = await self.templates.get(uuid.UUID(str(template_id)))
            if template is None:
                raise NotFoundError("Finding template", template_id)
            for field in (
                "title",
                "severity",
                "cvss_vector",
                "summary",
                "description",
                "impact",
                "remediation",
            ):
                if not data.get(field):
                    data[field] = getattr(template, field)
            for field in ("cwe_ids", "owasp_categories", "references"):
                if not data.get(field):
                    data[field] = list(getattr(template, field) or [])
            template.usage_count += 1

        vector = data.get("cvss_vector")
        if vector:
            score, derived = parse_cvss(vector)
            data["cvss_score"] = score
            # An explicit severity is respected — a tester may justifiably rate
            # a finding above or below its raw CVSS for business context — but
            # `None` means "not supplied", so the vector decides. The schema
            # deliberately has no default for exactly this reason.
            if data.get("severity") is None:
                data["severity"] = derived
        if data.get("severity") not in SEVERITIES:
            data["severity"] = "medium"

        finding = Finding(
            engagement_id=engagement.id,
            reference=await self.next_reference(engagement.id),
            discovered_by_id=actor.id,
            discovered_at=utcnow(),
            evidence=[],
            **{k: v for k, v in data.items() if hasattr(Finding, k)},
        )
        self.session.add(finding)
        await self.session.flush()

        await self.events.emit(
            action="finding.created",
            verb="recorded a finding",
            summary=(
                f"{actor.display_name} recorded {finding.reference} "
                f"({finding.severity}): {finding.title}"
            ),
            actor=actor,
            resource_type="finding",
            resource_id=finding.id,
            resource_label=f"{finding.reference} {finding.title}",
            icon="alert-triangle",
            severity="warning" if finding.severity in {"critical", "high"} else "info",
            context={"severity": finding.severity, "cvss": finding.cvss_score},
            request=request,
        )
        return finding

    async def update_finding(
        self, finding: Finding, payload: dict[str, Any], *, actor: User
    ) -> Finding:
        data = dict(payload)
        if data.get("cvss_vector"):
            score, derived = parse_cvss(data["cvss_vector"])
            data["cvss_score"] = score
            if data.get("severity") is None:
                data["severity"] = derived

        # A null severity means "leave it alone", not "set it to null".
        if "severity" in data and data["severity"] is None:
            del data["severity"]

        for field, value in data.items():
            if hasattr(finding, field):
                setattr(finding, field, value)
        await self.session.flush()
        return finding

    async def set_finding_status(
        self,
        finding: Finding,
        status: str,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Finding:
        valid = {"open", "confirmed", "remediated", "accepted_risk", "false_positive", "duplicate"}
        if status not in valid:
            raise BadRequestError(f"Unknown finding status '{status}'")

        previous = finding.status
        finding.status = status
        if status == "remediated" and finding.remediated_at is None:
            finding.remediated_at = utcnow()
        await self.session.flush()

        await self.events.emit(
            action="finding.status_changed",
            verb="updated a finding",
            summary=f"{actor.display_name} moved {finding.reference} from {previous} to {status}",
            actor=actor,
            resource_type="finding",
            resource_id=finding.id,
            resource_label=finding.reference,
            icon="alert-triangle",
            context={"from": previous, "to": status},
            request=request,
        )
        return finding

    async def retest(
        self, finding: Finding, *, passed: bool, actor: User, notes: str | None = None
    ) -> Finding:
        """Record verification that a fix actually works.

        A distinct step from remediation: "we fixed it" and "we confirmed the
        fix" are different claims, and a report should not conflate them.
        """
        finding.retested_at = utcnow()
        finding.retest_result = "passed" if passed else "failed"
        if passed:
            finding.status = "remediated"
        else:
            finding.status = "open"
        if notes:
            finding.extra = {**(finding.extra or {}), "retest_notes": notes}
        await self.session.flush()
        return finding

    async def list_findings(
        self,
        params: PageParams,
        *,
        engagement_id: uuid.UUID | None = None,
        severity: str | None = None,
        status: str | None = None,
    ) -> Page[Finding]:
        return await self.findings.paginate(
            params, engagement_id=engagement_id, severity=severity, status=status
        )

    async def count_open_findings(self, engagement_id: uuid.UUID) -> int:
        result = await self.session.execute(
            sa.select(sa.func.count())
            .select_from(Finding)
            .where(
                Finding.engagement_id == engagement_id,
                Finding.status.in_(["open", "confirmed"]),
                Finding.deleted_at.is_(None),
            )
        )
        return int(result.scalar_one())

    async def severity_breakdown(self, engagement_id: uuid.UUID) -> dict[str, int]:
        result = await self.session.execute(
            sa.select(Finding.severity, sa.func.count())
            .where(Finding.engagement_id == engagement_id, Finding.deleted_at.is_(None))
            .group_by(Finding.severity)
        )
        counts = {str(severity): int(count) for severity, count in result.all()}
        return {name: counts.get(name, 0) for name in SEVERITIES}

    # ------------------------------------------------------------ evidence
    async def add_evidence(
        self, finding: Finding, payload: dict[str, Any], *, actor: User
    ) -> Evidence:
        result = await self.session.execute(
            sa.select(sa.func.coalesce(sa.func.max(Evidence.position), -1)).where(
                Evidence.finding_id == finding.id
            )
        )
        position = int(result.scalar_one()) + 1

        evidence = Evidence(
            finding_id=finding.id,
            collected_by_id=actor.id,
            position=position,
            **{k: v for k, v in payload.items() if hasattr(Evidence, k)},
        )
        self.session.add(evidence)
        await self.session.flush()
        return evidence

    async def remove_evidence(self, finding: Finding, evidence_id: uuid.UUID) -> None:
        evidence = await self.session.get(Evidence, evidence_id)
        if evidence is None or evidence.finding_id != finding.id:
            raise NotFoundError("Evidence", evidence_id)
        await self.session.delete(evidence)
        await self.session.flush()

    # ----------------------------------------------------------- statistics
    async def statistics(self, engagement: Engagement) -> dict[str, Any]:
        breakdown = await self.severity_breakdown(engagement.id)
        open_count = await self.count_open_findings(engagement.id)

        result = await self.session.execute(
            sa.select(Finding.status, sa.func.count())
            .where(Finding.engagement_id == engagement.id, Finding.deleted_at.is_(None))
            .group_by(Finding.status)
        )
        by_status = {str(status): int(count) for status, count in result.all()}

        target_count = await self.session.execute(
            sa.select(sa.func.count())
            .select_from(Target)
            .where(Target.engagement_id == engagement.id)
        )

        total = sum(breakdown.values())
        # A single headline number for the engagement, weighted so one critical
        # is not washed out by a dozen informational findings.
        weights = {"critical": 10, "high": 6, "medium": 3, "low": 1, "info": 0}
        risk_score = sum(breakdown[name] * weights[name] for name in SEVERITIES)

        return {
            "total_findings": total,
            "open_findings": open_count,
            "by_severity": breakdown,
            "by_status": by_status,
            "targets": int(target_count.scalar_one()),
            "risk_score": risk_score,
            "highest_severity": next((name for name in SEVERITIES if breakdown[name]), "none"),
        }
