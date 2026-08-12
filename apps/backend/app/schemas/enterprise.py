# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Schemas for the enterprise feature set: MFA, SSO, teams, quotas, roles,
webhooks, jobs, image scanning and the pen-test domain.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from pydantic import Field, field_validator, model_validator

from app.schemas.common import SchemaBase, StrictSchemaBase

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
_CVSS_RE = re.compile(
    r"^CVSS:3\.[01]/AV:[NALP]/AC:[LH]/PR:[NLH]/UI:[NR]/S:[UC]/C:[NLH]/I:[NLH]/A:[NLH]$"
)

SEVERITIES = ("critical", "high", "medium", "low", "info")


# ================================================================== MFA


class MfaStatusResponse(SchemaBase):
    enabled: bool
    enrolment_pending: bool
    required: bool
    label: str | None = None
    last_used_at: datetime | None = None
    recovery_codes_remaining: int


class MfaEnrolmentResponse(SchemaBase):
    """Returned **once**. The secret is never retrievable again."""

    method_id: str
    secret: str = Field(description="Base32 TOTP secret. Store it now — shown only once.")
    provisioning_uri: str = Field(description="otpauth:// URI for a QR code.")
    recovery_codes: list[str] = Field(
        description="Single-use codes that bypass the second factor. Store them securely."
    )


class MfaCodeRequest(StrictSchemaBase):
    code: str = Field(min_length=6, max_length=32, description="TOTP code or recovery code.")


class MfaBeginRequest(StrictSchemaBase):
    label: str | None = Field(default=None, max_length=120)


# ================================================================== SSO


class IdentityProviderCreate(StrictSchemaBase):
    slug: str = Field(min_length=3, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    issuer: str = Field(min_length=1, max_length=500)
    client_id: str = Field(min_length=1, max_length=320)
    client_secret: str = Field(min_length=1, description="Encrypted at rest; never returned.")
    scopes: list[str] = Field(default_factory=lambda: ["openid", "profile", "email"])
    role_mapping: dict[str, dict[str, str]] = Field(
        default_factory=dict,
        description='Claim to role, e.g. {"groups": {"sec-admins": "administrator"}}',
    )
    default_role: str = Field(default="student")
    auto_provision: bool = True
    allowed_domains: list[str] = Field(default_factory=list)
    enabled: bool = False
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    userinfo_endpoint: str | None = None
    jwks_uri: str | None = None

    @field_validator("slug")
    @classmethod
    def _check_slug(cls, value: str) -> str:
        candidate = value.strip().lower()
        if not _SLUG_RE.match(candidate):
            raise ValueError("Slug must be lowercase alphanumeric with hyphens, 3–64 characters")
        return candidate

    @field_validator("issuer")
    @classmethod
    def _https_issuer(cls, value: str) -> str:
        candidate = value.strip().rstrip("/")
        if not candidate.startswith(("https://", "http://")):
            raise ValueError("Issuer must be an absolute URL")
        if candidate.startswith("http://") and "localhost" not in candidate:
            # An OIDC issuer over plaintext HTTP exposes tokens in transit.
            raise ValueError("Issuer must use HTTPS except for localhost")
        return candidate


class IdentityProviderUpdate(StrictSchemaBase):
    name: str | None = Field(default=None, max_length=160)
    client_secret: str | None = None
    scopes: list[str] | None = None
    role_mapping: dict[str, dict[str, str]] | None = None
    default_role: str | None = None
    auto_provision: bool | None = None
    allowed_domains: list[str] | None = None
    enabled: bool | None = None


class IdentityProviderResponse(SchemaBase):
    """The client secret is deliberately absent from every response."""

    id: str
    slug: str
    name: str
    kind: str
    enabled: bool
    issuer: str
    client_id: str
    scopes: list[str]
    role_mapping: dict[str, Any]
    default_role: str
    auto_provision: bool
    allowed_domains: list[str]
    last_login_at: datetime | None = None
    login_count: int
    created_at: datetime


class SSOProviderSummary(SchemaBase):
    """Shown on the unauthenticated login screen — no configuration leaks."""

    slug: str
    name: str
    kind: str


# ============================================================== teams


class TeamCreate(StrictSchemaBase):
    slug: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    description: str | None = None
    color: str = Field(default="#38bdf8", max_length=16)
    max_labs: int | None = Field(default=None, ge=0)
    max_running_labs: int | None = Field(default=None, ge=0)
    max_memory_mb: int | None = Field(default=None, ge=0)
    max_storage_mb: int | None = Field(default=None, ge=0)


class TeamUpdate(StrictSchemaBase):
    name: str | None = Field(default=None, max_length=160)
    description: str | None = None
    color: str | None = Field(default=None, max_length=16)
    max_labs: int | None = Field(default=None, ge=0)
    max_running_labs: int | None = Field(default=None, ge=0)
    max_memory_mb: int | None = Field(default=None, ge=0)
    max_storage_mb: int | None = Field(default=None, ge=0)


class TeamMemberResponse(SchemaBase):
    user_id: str
    username: str | None = None
    full_name: str | None = None
    team_role: str
    created_at: datetime


class TeamResponse(SchemaBase):
    id: str
    slug: str
    name: str
    description: str | None = None
    color: str
    max_labs: int | None = None
    max_running_labs: int | None = None
    max_memory_mb: int | None = None
    max_storage_mb: int | None = None
    member_count: int = 0
    created_at: datetime


class TeamMemberAdd(StrictSchemaBase):
    user_id: str
    team_role: str = Field(default="member", pattern="^(owner|member)$")


# ============================================================== quotas


class QuotaResponse(SchemaBase):
    """Effective limits plus current usage. ``0`` means unlimited."""

    max_labs: int
    max_running_labs: int
    max_memory_mb: int
    max_storage_mb: int
    #: Which scope each limit came from: user, team:<slug>, or global.
    source: dict[str, str]
    used_labs: int
    used_running_labs: int
    used_memory_mb: int
    used_storage_mb: int


class UserQuotaUpdate(StrictSchemaBase):
    """Null clears the override and re-inherits from team, then global."""

    max_labs: int | None = Field(default=None, ge=0)
    max_running_labs: int | None = Field(default=None, ge=0)
    max_memory_mb: int | None = Field(default=None, ge=0)


# ========================================================== custom roles


class CustomRoleCreate(StrictSchemaBase):
    slug: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    description: str | None = None
    permissions: list[str] = Field(default_factory=list)
    inherits_role: str | None = None


class CustomRoleUpdate(StrictSchemaBase):
    name: str | None = Field(default=None, max_length=160)
    description: str | None = None
    permissions: list[str] | None = None
    inherits_role: str | None = None


class CustomRoleResponse(SchemaBase):
    id: str
    slug: str
    name: str
    description: str | None = None
    permissions: list[str]
    inherits_role: str | None = None
    is_system: bool
    created_at: datetime


class RoleGrantRequest(StrictSchemaBase):
    role_id: str
    expires_at: datetime | None = Field(
        default=None, description="Time-boxed grant for just-in-time elevation."
    )
    reason: str | None = Field(default=None, max_length=500)


# ============================================================ webhooks


class WebhookCreate(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=160)
    url: str = Field(min_length=1, max_length=1000)
    events: list[str] = Field(default_factory=lambda: ["*"])
    headers: dict[str, str] = Field(default_factory=dict)

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        candidate = value.strip()
        if not candidate.startswith(("http://", "https://")):
            raise ValueError("Webhook URL must start with http:// or https://")
        return candidate


class WebhookUpdate(StrictSchemaBase):
    name: str | None = Field(default=None, max_length=160)
    url: str | None = Field(default=None, max_length=1000)
    events: list[str] | None = None
    headers: dict[str, str] | None = None
    enabled: bool | None = None


class WebhookResponse(SchemaBase):
    id: str
    name: str
    url: str
    events: list[str]
    enabled: bool
    consecutive_failures: int
    disabled_reason: str | None = None
    last_delivery_at: datetime | None = None
    last_status_code: int | None = None
    created_at: datetime


class WebhookCreatedResponse(WebhookResponse):
    secret: str = Field(description="HMAC signing secret. Shown once — store it in your receiver.")


class WebhookDeliveryResponse(SchemaBase):
    id: str
    event: str
    attempt: int
    succeeded: bool
    status_code: int | None = None
    error: str | None = None
    duration_ms: int | None = None
    created_at: datetime


# ================================================================ jobs


class JobResponse(SchemaBase):
    id: str
    kind: str
    status: str
    priority: int
    attempts: int
    max_attempts: int
    run_after: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None
    last_error: str | None = None
    result: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class JobQueueStats(SchemaBase):
    pending: int
    running: int
    succeeded: int
    failed: int
    dead: int
    cancelled: int
    registered_kinds: list[str]
    worker_running: bool


# ======================================================== image scanning


class ImageScanResponse(SchemaBase):
    id: str
    reference: str
    digest: str | None = None
    scanner: str
    status: str
    status_message: str | None = None
    critical_count: int
    high_count: int
    medium_count: int
    low_count: int
    unknown_count: int
    total_count: int
    worst_severity: str
    vulnerabilities: list[dict[str, Any]] = Field(default_factory=list)
    scanned_at: datetime | None = None
    created_at: datetime


class ImageScanRequest(StrictSchemaBase):
    reference: str = Field(min_length=1, max_length=400)
    force: bool = False


# ========================================================== engagements


class EngagementCreate(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=160)
    client_name: str | None = Field(default=None, max_length=200)
    description: str | None = None
    kind: str = Field(default="web")
    methodology: str = Field(default="grey_box", pattern="^(black_box|grey_box|white_box)$")
    scope_in: list[str] = Field(default_factory=list)
    scope_out: list[str] = Field(default_factory=list)
    rules_of_engagement: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None

    @model_validator(mode="after")
    def _dates_ordered(self) -> EngagementCreate:
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValueError("'ends_on' must not be earlier than 'starts_on'")
        return self


class EngagementUpdate(StrictSchemaBase):
    name: str | None = Field(default=None, max_length=200)
    client_name: str | None = Field(default=None, max_length=200)
    description: str | None = None
    kind: str | None = None
    methodology: str | None = None
    scope_in: list[str] | None = None
    scope_out: list[str] | None = None
    rules_of_engagement: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None


class EngagementStatusRequest(StrictSchemaBase):
    status: str = Field(pattern="^(draft|scoping|active|reporting|complete|cancelled)$")


class TargetCreate(StrictSchemaBase):
    identifier: str = Field(min_length=1, max_length=400)
    kind: str = Field(default="host")
    description: str | None = Field(default=None, max_length=500)
    criticality: str = Field(default="medium", pattern="^(critical|high|medium|low)$")
    lab_id: str | None = None
    in_scope: bool = True


class TargetResponse(SchemaBase):
    id: str
    engagement_id: str
    identifier: str
    kind: str
    description: str | None = None
    criticality: str
    lab_id: str | None = None
    in_scope: bool
    created_at: datetime


class EngagementResponse(SchemaBase):
    id: str
    slug: str
    name: str
    client_name: str | None = None
    description: str | None = None
    status: str
    kind: str
    methodology: str
    scope_in: list[str]
    scope_out: list[str]
    rules_of_engagement: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    owner_id: str
    targets: list[TargetResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class EngagementStatistics(SchemaBase):
    total_findings: int
    open_findings: int
    by_severity: dict[str, int]
    by_status: dict[str, int]
    targets: int
    #: Weighted headline number, so one critical is not washed out by many
    #: informational findings.
    risk_score: int
    highest_severity: str


# ============================================================= findings


class FindingCreate(StrictSchemaBase):
    title: str = Field(min_length=1, max_length=300)
    #: Optional so "not supplied" is distinguishable from "explicitly medium".
    #: When omitted, it is derived from `cvss_vector` if one is given, and
    #: falls back to medium otherwise. A default here would silently override
    #: the CVSS-derived severity on every finding.
    severity: str | None = Field(
        default=None,
        pattern="^(critical|high|medium|low|info)$",
        description="Omit to derive from the CVSS vector.",
    )
    cvss_vector: str | None = None
    status: str = Field(default="open")
    summary: str | None = None
    description: str | None = None
    reproduction: str | None = None
    impact: str | None = None
    remediation: str | None = None
    cwe_ids: list[str] = Field(default_factory=list)
    cve_ids: list[str] = Field(default_factory=list)
    owasp_categories: list[str] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)
    affected_components: list[str] = Field(default_factory=list)
    target_id: str | None = None
    lab_id: str | None = None
    template_id: str | None = Field(default=None, description="Prefill from a finding template.")

    @field_validator("cvss_vector")
    @classmethod
    def _check_vector(cls, value: str | None) -> str | None:
        if not value:
            return None
        candidate = value.strip().upper()
        if not _CVSS_RE.match(candidate):
            raise ValueError(
                "Invalid CVSS v3.1 base vector. Expected e.g. "
                "'CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H'"
            )
        return candidate


class FindingUpdate(StrictSchemaBase):
    title: str | None = Field(default=None, max_length=300)
    severity: str | None = Field(default=None, pattern="^(critical|high|medium|low|info)$")
    cvss_vector: str | None = None
    summary: str | None = None
    description: str | None = None
    reproduction: str | None = None
    impact: str | None = None
    remediation: str | None = None
    cwe_ids: list[str] | None = None
    cve_ids: list[str] | None = None
    owasp_categories: list[str] | None = None
    references: list[str] | None = None
    affected_components: list[str] | None = None
    target_id: str | None = None
    lab_id: str | None = None


class FindingStatusRequest(StrictSchemaBase):
    status: str = Field(
        pattern="^(open|confirmed|remediated|accepted_risk|false_positive|duplicate)$"
    )


class RetestRequest(StrictSchemaBase):
    passed: bool
    notes: str | None = Field(default=None, max_length=2000)


class EvidenceCreate(StrictSchemaBase):
    kind: str = Field(
        default="note",
        pattern="^(screenshot|pcap|log|request_response|command_output|file|note)$",
    )
    caption: str | None = Field(default=None, max_length=500)
    content: str | None = None
    content_language: str | None = Field(default=None, max_length=32)
    storage_object_id: str | None = None

    @model_validator(mode="after")
    def _needs_content(self) -> EvidenceCreate:
        if not self.content and not self.storage_object_id:
            raise ValueError("Evidence needs either inline 'content' or a 'storage_object_id'")
        return self


class EvidenceResponse(SchemaBase):
    id: str
    finding_id: str
    kind: str
    caption: str | None = None
    content: str | None = None
    content_language: str | None = None
    storage_object_id: str | None = None
    position: int
    checksum_sha256: str | None = None
    created_at: datetime


class FindingResponse(SchemaBase):
    id: str
    engagement_id: str
    reference: str
    title: str
    severity: str
    cvss_vector: str | None = None
    cvss_score: float | None = None
    status: str
    summary: str | None = None
    description: str | None = None
    reproduction: str | None = None
    impact: str | None = None
    remediation: str | None = None
    cwe_ids: list[str]
    cve_ids: list[str]
    owasp_categories: list[str]
    references: list[str]
    affected_components: list[str]
    target_id: str | None = None
    lab_id: str | None = None
    discovered_by_id: str | None = None
    discovered_at: datetime | None = None
    remediated_at: datetime | None = None
    retested_at: datetime | None = None
    retest_result: str | None = None
    evidence: list[EvidenceResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class FindingTemplateResponse(SchemaBase):
    id: str
    slug: str
    title: str
    severity: str
    cvss_vector: str | None = None
    category: str
    summary: str | None = None
    description: str | None = None
    impact: str | None = None
    remediation: str | None = None
    cwe_ids: list[str]
    owasp_categories: list[str]
    references: list[str]
    is_builtin: bool
    usage_count: int


class CvssRequest(StrictSchemaBase):
    vector: str


class CvssResponse(SchemaBase):
    vector: str
    score: float
    severity: str


# ============================================================ audit chain


class AuditChainVerification(SchemaBase):
    """Result of recomputing the audit hash chain."""

    valid: bool
    checked: int
    detail: str
    head_sequence: int | None = None
    head_hash: str | None = None
    broken_at_sequence: int | None = None
    broken_entry_id: str | None = None


# ============================================================== session


class SessionPolicyResponse(SchemaBase):
    idle_timeout_seconds: int
    absolute_timeout_seconds: int
    max_concurrent_sessions: int
    mfa_required_globally: bool
    mfa_enforce_for_admins: bool
    sso_enabled: bool
