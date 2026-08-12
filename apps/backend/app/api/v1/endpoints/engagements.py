# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Engagements, targets, findings and evidence.

This is the layer that makes CyberForge a pen-testing platform rather than a
lab runner: a scoped engagement, assets under test, findings with CVSS and
evidence, and a status workflow that ends in a report.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import (
    CurrentUser,
    EngagementServiceDep,
    Pagination,
    RequestCtx,
    require,
)
from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.permissions import Permission
from app.db.base import utcnow
from app.models.engagement import Engagement, Evidence, Finding
from app.models.user import User
from app.schemas.common import MessageResponse, PageResponse
from app.schemas.enterprise import (
    CvssRequest,
    CvssResponse,
    EngagementCreate,
    EngagementResponse,
    EngagementStatistics,
    EngagementStatusRequest,
    EngagementUpdate,
    EvidenceCreate,
    EvidenceResponse,
    FindingCreate,
    FindingResponse,
    FindingStatusRequest,
    FindingTemplateResponse,
    FindingUpdate,
    RetestRequest,
    TargetCreate,
    TargetResponse,
)
from app.services.engagement_service import EngagementService, parse_cvss

router = APIRouter(tags=["Engagements"])


# ------------------------------------------------------------- serialisation


def _target_dict(target: Any) -> dict[str, Any]:
    return {
        "id": str(target.id),
        "engagement_id": str(target.engagement_id),
        "identifier": target.identifier,
        "kind": target.kind,
        "description": target.description,
        "criticality": target.criticality,
        "lab_id": str(target.lab_id) if target.lab_id else None,
        "in_scope": target.in_scope,
        "created_at": target.created_at,
    }


def _engagement_dict(engagement: Engagement) -> dict[str, Any]:
    return {
        "id": str(engagement.id),
        "slug": engagement.slug,
        "name": engagement.name,
        "client_name": engagement.client_name,
        "description": engagement.description,
        "status": engagement.status,
        "kind": engagement.kind,
        "methodology": engagement.methodology,
        "scope_in": list(engagement.scope_in or []),
        "scope_out": list(engagement.scope_out or []),
        "rules_of_engagement": engagement.rules_of_engagement,
        "starts_on": engagement.starts_on,
        "ends_on": engagement.ends_on,
        "owner_id": str(engagement.owner_id),
        "targets": [_target_dict(t) for t in engagement.targets],
        "created_at": engagement.created_at,
        "updated_at": engagement.updated_at,
    }


def _evidence_dict(evidence: Evidence) -> dict[str, Any]:
    return {
        "id": str(evidence.id),
        "finding_id": str(evidence.finding_id),
        "kind": evidence.kind,
        "caption": evidence.caption,
        "content": evidence.content,
        "content_language": evidence.content_language,
        "storage_object_id": (
            str(evidence.storage_object_id) if evidence.storage_object_id else None
        ),
        "position": evidence.position,
        "checksum_sha256": evidence.checksum_sha256,
        "created_at": evidence.created_at,
    }


def _finding_dict(finding: Finding, *, with_evidence: bool = True) -> dict[str, Any]:
    return {
        "id": str(finding.id),
        "engagement_id": str(finding.engagement_id),
        "reference": finding.reference,
        "title": finding.title,
        "severity": finding.severity,
        "cvss_vector": finding.cvss_vector,
        "cvss_score": finding.cvss_score,
        "status": finding.status,
        "summary": finding.summary,
        "description": finding.description,
        "reproduction": finding.reproduction,
        "impact": finding.impact,
        "remediation": finding.remediation,
        "cwe_ids": list(finding.cwe_ids or []),
        "cve_ids": list(finding.cve_ids or []),
        "owasp_categories": list(finding.owasp_categories or []),
        "references": list(finding.references or []),
        "affected_components": list(finding.affected_components or []),
        "target_id": str(finding.target_id) if finding.target_id else None,
        "lab_id": str(finding.lab_id) if finding.lab_id else None,
        "discovered_by_id": (str(finding.discovered_by_id) if finding.discovered_by_id else None),
        "discovered_at": finding.discovered_at,
        "remediated_at": finding.remediated_at,
        "retested_at": finding.retested_at,
        "retest_result": finding.retest_result,
        "evidence": [_evidence_dict(e) for e in finding.evidence] if with_evidence else [],
        "created_at": finding.created_at,
        "updated_at": finding.updated_at,
    }


def _ensure_can_read(engagement: Engagement, user: User) -> None:
    """Owner, team member, or a holder of ``engagement:manage_all``.

    `engagement:read` is part of the base grant every authenticated role holds,
    so without this an ordinary student could read every engagement in the
    deployment — including client names, reproduction steps and evidence.
    Reported as 404 rather than 403 so the endpoint does not confirm that an
    engagement with that id exists.
    """
    if engagement.owner_id == user.id:
        return
    if Permission.ENGAGEMENT_MANAGE_ALL in user.permissions:
        return
    if engagement.team_id is not None and engagement.team_id in _team_ids(user):
        return
    raise NotFoundError("Engagement", engagement.id)


def _team_ids(user: User) -> set[uuid.UUID]:
    """Teams the caller belongs to. Loaded with the user, so no extra query."""
    return {membership.team_id for membership in (user.team_memberships or [])}


def _ensure_can_modify(engagement: Engagement, user: User) -> None:
    """Owner, or anyone holding ``engagement:manage_all``."""
    if engagement.owner_id == user.id:
        return
    if Permission.ENGAGEMENT_MANAGE_ALL in user.permissions:
        return
    raise PermissionDeniedError(
        "Only the engagement owner can change this engagement",
        required=Permission.ENGAGEMENT_MANAGE_ALL.value,
    )


# ---------------------------------------------------------------- engagements


@router.get(
    "/engagements",
    response_model=PageResponse[EngagementResponse],
    summary="List engagements",
)
async def list_engagements(
    engagements: EngagementServiceDep,
    params: Pagination,
    user: CurrentUser,
    _: Annotated[Any, Depends(require(Permission.ENGAGEMENT_READ))],
    engagement_status: str | None = Query(None, alias="status"),
    mine: bool = Query(False, description="Restrict to engagements you own."),
) -> PageResponse[EngagementResponse]:
    page = await engagements.list_engagements(
        params,
        status=engagement_status,
        owner_id=user.id if mine else None,
    )
    return PageResponse.from_page(
        page, [EngagementResponse.model_validate(_engagement_dict(e)) for e in page.items]
    )


@router.post(
    "/engagements",
    response_model=EngagementResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Open an engagement",
    description=(
        "Scope is recorded as two lists. Recording what is **out** of scope matters as much "
        "as what is in it — it is the record that a tester stayed within authorisation."
    ),
)
async def create_engagement(
    payload: EngagementCreate,
    engagements: EngagementServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.ENGAGEMENT_CREATE))],
) -> EngagementResponse:
    engagement = await engagements.create(payload.model_dump(), owner=user, request=request_ctx)
    return EngagementResponse.model_validate(_engagement_dict(engagement))


@router.get(
    "/engagements/{engagement_id}", response_model=EngagementResponse, summary="Get an engagement"
)
async def get_engagement(
    engagement_id: uuid.UUID,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.ENGAGEMENT_READ))],
) -> EngagementResponse:
    engagement = await engagements.get(engagement_id)
    _ensure_can_read(engagement, user)
    return EngagementResponse.model_validate(_engagement_dict(engagement))


@router.patch(
    "/engagements/{engagement_id}",
    response_model=EngagementResponse,
    summary="Update an engagement",
)
async def update_engagement(
    engagement_id: uuid.UUID,
    payload: EngagementUpdate,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.ENGAGEMENT_UPDATE))],
) -> EngagementResponse:
    engagement = await engagements.get(engagement_id)
    _ensure_can_modify(engagement, user)
    await engagements.update(engagement, payload.model_dump(exclude_unset=True), actor=user)
    return EngagementResponse.model_validate(_engagement_dict(engagement))


@router.post(
    "/engagements/{engagement_id}/status",
    response_model=EngagementResponse,
    summary="Change engagement status",
    description=(
        "`draft → scoping → active → reporting → complete`, or `cancelled` at any point.\n\n"
        "Completing an engagement with open findings is refused: they are either real and "
        "belong in the report, or they should be explicitly triaged as accepted risk or "
        "false positives first."
    ),
)
async def set_engagement_status(
    engagement_id: uuid.UUID,
    payload: EngagementStatusRequest,
    engagements: EngagementServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.ENGAGEMENT_UPDATE))],
) -> EngagementResponse:
    engagement = await engagements.get(engagement_id)
    _ensure_can_modify(engagement, user)
    await engagements.set_status(engagement, payload.status, actor=user, request=request_ctx)
    return EngagementResponse.model_validate(_engagement_dict(engagement))


@router.get(
    "/engagements/{engagement_id}/statistics",
    response_model=EngagementStatistics,
    summary="Engagement statistics",
    description=(
        "`risk_score` weights findings by severity (critical 10, high 6, medium 3, low 1, "
        "info 0) so a single critical is not washed out by a dozen informational notes."
    ),
)
async def engagement_statistics(
    engagement_id: uuid.UUID,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.ENGAGEMENT_READ))],
) -> EngagementStatistics:
    engagement = await engagements.get(engagement_id)
    _ensure_can_read(engagement, user)
    return EngagementStatistics.model_validate(await engagements.statistics(engagement))


@router.delete(
    "/engagements/{engagement_id}", response_model=MessageResponse, summary="Delete an engagement"
)
async def delete_engagement(
    engagement_id: uuid.UUID,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.ENGAGEMENT_DELETE))],
) -> MessageResponse:
    engagement = await engagements.get(engagement_id)
    _ensure_can_modify(engagement, user)
    engagement.deleted_at = utcnow()
    await engagements.session.flush()
    return MessageResponse(
        message=f"Engagement '{engagement.name}' deleted",
        detail="Soft-deleted: findings and evidence are retained.",
    )


# -------------------------------------------------------------------- targets


@router.post(
    "/engagements/{engagement_id}/targets",
    response_model=TargetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a target",
    description="Link `lab_id` to the lab that emulates the asset, so findings stay reproducible.",
)
async def add_target(
    engagement_id: uuid.UUID,
    payload: TargetCreate,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.ENGAGEMENT_UPDATE))],
) -> TargetResponse:
    engagement = await engagements.get(engagement_id)
    _ensure_can_modify(engagement, user)

    data = payload.model_dump()
    if data.get("lab_id"):
        data["lab_id"] = uuid.UUID(str(data["lab_id"]))
    target = await engagements.add_target(engagement, data)
    return TargetResponse.model_validate(_target_dict(target))


@router.delete(
    "/engagements/{engagement_id}/targets/{target_id}",
    response_model=MessageResponse,
    summary="Remove a target",
)
async def remove_target(
    engagement_id: uuid.UUID,
    target_id: uuid.UUID,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.ENGAGEMENT_UPDATE))],
) -> MessageResponse:
    engagement = await engagements.get(engagement_id)
    _ensure_can_modify(engagement, user)
    await engagements.remove_target(engagement, target_id)
    return MessageResponse(message="Target removed")


# ------------------------------------------------------------------ findings


async def _finding_for(
    engagements: EngagementService, finding_id: uuid.UUID, user: User
) -> Finding:
    """Load a finding the caller is entitled to see.

    A finding is reached by its own id, so the entitlement check has to walk up
    to its engagement — otherwise `finding:read` (a base grant) would expose
    every finding in the deployment.
    """
    finding = await engagements.findings.get(finding_id)
    if finding is None:
        raise NotFoundError("Finding", finding_id)
    _ensure_can_read(await engagements.get(finding.engagement_id), user)
    return finding


@router.get(
    "/engagements/{engagement_id}/findings",
    response_model=PageResponse[FindingResponse],
    summary="List findings",
)
async def list_findings(
    engagement_id: uuid.UUID,
    engagements: EngagementServiceDep,
    params: Pagination,
    user: Annotated[Any, Depends(require(Permission.FINDING_READ))],
    severity: str | None = None,
    finding_status: str | None = Query(None, alias="status"),
) -> PageResponse[FindingResponse]:
    _ensure_can_read(await engagements.get(engagement_id), user)
    page = await engagements.list_findings(
        params, engagement_id=engagement_id, severity=severity, status=finding_status
    )
    return PageResponse.from_page(
        page, [FindingResponse.model_validate(_finding_dict(f)) for f in page.items]
    )


@router.post(
    "/engagements/{engagement_id}/findings",
    response_model=FindingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record a finding",
    description=(
        "Supply `cvss_vector` and the base score and severity are computed locally — no "
        "network call, so this works air-gapped.\n\n"
        "Supply `template_id` to prefill boilerplate from a finding template; any field you "
        "set explicitly wins over the template."
    ),
)
async def create_finding(
    engagement_id: uuid.UUID,
    payload: FindingCreate,
    engagements: EngagementServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.FINDING_WRITE))],
) -> FindingResponse:
    engagement = await engagements.get(engagement_id)
    data = payload.model_dump()
    for key in ("target_id", "lab_id"):
        if data.get(key):
            data[key] = uuid.UUID(str(data[key]))
    finding = await engagements.create_finding(engagement, data, actor=user, request=request_ctx)
    return FindingResponse.model_validate(_finding_dict(finding))


@router.get("/findings/{finding_id}", response_model=FindingResponse, summary="Get a finding")
async def get_finding(
    finding_id: uuid.UUID,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.FINDING_READ))],
) -> FindingResponse:
    finding = await _finding_for(engagements, finding_id, user)
    return FindingResponse.model_validate(_finding_dict(finding))


@router.patch("/findings/{finding_id}", response_model=FindingResponse, summary="Update a finding")
async def update_finding(
    finding_id: uuid.UUID,
    payload: FindingUpdate,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.FINDING_WRITE))],
) -> FindingResponse:
    finding = await _finding_for(engagements, finding_id, user)
    data = payload.model_dump(exclude_unset=True)
    for key in ("target_id", "lab_id"):
        if data.get(key):
            data[key] = uuid.UUID(str(data[key]))
    await engagements.update_finding(finding, data, actor=user)
    return FindingResponse.model_validate(_finding_dict(finding))


@router.post(
    "/findings/{finding_id}/status",
    response_model=FindingResponse,
    summary="Triage a finding",
    description="`open`, `confirmed`, `remediated`, `accepted_risk`, `false_positive`, `duplicate`.",
)
async def set_finding_status(
    finding_id: uuid.UUID,
    payload: FindingStatusRequest,
    engagements: EngagementServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.FINDING_WRITE))],
) -> FindingResponse:
    finding = await _finding_for(engagements, finding_id, user)
    await engagements.set_finding_status(finding, payload.status, actor=user, request=request_ctx)
    return FindingResponse.model_validate(_finding_dict(finding))


@router.post(
    "/findings/{finding_id}/retest",
    response_model=FindingResponse,
    summary="Record a retest",
    description=(
        "Verification that a fix actually works — a distinct claim from 'we fixed it'. "
        "A failed retest reopens the finding."
    ),
)
async def retest_finding(
    finding_id: uuid.UUID,
    payload: RetestRequest,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.FINDING_WRITE))],
) -> FindingResponse:
    finding = await _finding_for(engagements, finding_id, user)
    await engagements.retest(finding, passed=payload.passed, actor=user, notes=payload.notes)
    return FindingResponse.model_validate(_finding_dict(finding))


@router.delete("/findings/{finding_id}", response_model=MessageResponse, summary="Delete a finding")
async def delete_finding(
    finding_id: uuid.UUID,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.FINDING_DELETE))],
) -> MessageResponse:
    finding = await _finding_for(engagements, finding_id, user)
    finding.deleted_at = utcnow()
    await engagements.session.flush()
    return MessageResponse(message=f"Finding {finding.reference} deleted")


# ------------------------------------------------------------------ evidence


@router.post(
    "/findings/{finding_id}/evidence",
    response_model=EvidenceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Attach evidence",
    description=(
        "Either inline `content` (a request/response pair, a command transcript) or a "
        "`storage_object_id` pointing at an uploaded artefact. Both are common in a real "
        "assessment, so both are first-class."
    ),
)
async def add_evidence(
    finding_id: uuid.UUID,
    payload: EvidenceCreate,
    engagements: EngagementServiceDep,
    user: Annotated[Any, Depends(require(Permission.FINDING_WRITE))],
) -> EvidenceResponse:
    finding = await _finding_for(engagements, finding_id, user)

    data = payload.model_dump()
    if data.get("storage_object_id"):
        data["storage_object_id"] = uuid.UUID(str(data["storage_object_id"]))
    evidence = await engagements.add_evidence(finding, data, actor=user)
    return EvidenceResponse.model_validate(_evidence_dict(evidence))


@router.delete(
    "/findings/{finding_id}/evidence/{evidence_id}",
    response_model=MessageResponse,
    summary="Remove evidence",
)
async def remove_evidence(
    finding_id: uuid.UUID,
    evidence_id: uuid.UUID,
    engagements: EngagementServiceDep,
    _: Annotated[Any, Depends(require(Permission.FINDING_WRITE))],
) -> MessageResponse:
    finding = await engagements.findings.get(finding_id)
    if finding is None:
        raise NotFoundError("Finding", finding_id)
    await engagements.remove_evidence(finding, evidence_id)
    return MessageResponse(message="Evidence removed")


# ------------------------------------------------------------------ helpers


@router.get(
    "/finding-templates",
    response_model=list[FindingTemplateResponse],
    summary="List finding templates",
)
async def list_templates(
    engagements: EngagementServiceDep,
    _: Annotated[Any, Depends(require(Permission.FINDING_READ))],
    category: str | None = None,
) -> list[FindingTemplateResponse]:
    filters: dict[str, Any] = {"category": category} if category else {}
    templates = await engagements.templates.list_all(**filters)
    return [
        FindingTemplateResponse.model_validate(
            {
                "id": str(t.id),
                "slug": t.slug,
                "title": t.title,
                "severity": t.severity,
                "cvss_vector": t.cvss_vector,
                "category": t.category,
                "summary": t.summary,
                "description": t.description,
                "impact": t.impact,
                "remediation": t.remediation,
                "cwe_ids": list(t.cwe_ids or []),
                "owasp_categories": list(t.owasp_categories or []),
                "references": list(t.references or []),
                "is_builtin": t.is_builtin,
                "usage_count": t.usage_count,
            }
        )
        for t in templates
    ]


@router.post(
    "/cvss/score",
    response_model=CvssResponse,
    summary="Score a CVSS v3.1 vector",
    description=(
        "Computes the base score locally from the vector string — no network call, so it "
        "works in an air-gapped deployment."
    ),
)
async def score_cvss(
    payload: CvssRequest,
    _: Annotated[Any, Depends(require(Permission.FINDING_READ))],
) -> CvssResponse:
    score, severity = parse_cvss(payload.vector)
    return CvssResponse(vector=payload.vector.strip().upper(), score=score, severity=severity)
