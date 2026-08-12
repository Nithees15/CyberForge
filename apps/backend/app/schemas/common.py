# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Shared schema primitives: base config, pagination envelope, error shapes."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Generic, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.core.pagination import Page

T = TypeVar("T")

_SLUG_RE = re.compile(r"[^a-z0-9]+")


#: Reserved TLDs that CyberForge deliberately permits in email addresses.
#
# `email_validator` refuses special-use domains by default, which is correct for
# a public SaaS and wrong here: CyberForge is local-first, its *documented*
# bootstrap administrator is `admin@cyberforge.local`, and operators on an
# isolated lab network legitimately use `.local`, `.internal` and `.lan`
# addresses. Rejecting them would make the shipped default configuration
# invalid.
#
# The library exposes this only as a module-level list, so it is adjusted once
# at import time rather than per-call.
_PERMITTED_SPECIAL_USE_DOMAINS = frozenset({"local", "internal", "lan", "home", "corp", "test"})


def _configure_email_validator() -> None:
    import email_validator  # noqa: PLC0415

    email_validator.SPECIAL_USE_DOMAIN_NAMES = [
        name
        for name in email_validator.SPECIAL_USE_DOMAIN_NAMES
        if name.lower().lstrip(".") not in _PERMITTED_SPECIAL_USE_DOMAINS
    ]


_configure_email_validator()


def _validate_email(value: str) -> str:
    """Validate an email address, permitting local-network domains.

    Deliverability is explicitly *not* checked — no DNS lookup is performed,
    because a local-first platform must not make a network call to validate a
    form field. Syntax and domain form are still enforced.
    """
    from email_validator import EmailNotValidError, validate_email  # noqa: PLC0415

    try:
        result = validate_email(value.strip(), check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError(str(exc)) from exc
    return result.normalized.lower()


#: Email address type used across the API. See :func:`_validate_email`.
EmailAddress = Annotated[str, AfterValidator(_validate_email)]


class SchemaBase(BaseModel):
    """Base for request/response models.

    ``from_attributes`` lets any response model be built straight from an ORM
    instance; ``extra="forbid"`` on *input* models is applied per-class so a
    typo in a request body is a 422 rather than a silently ignored field.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class StrictSchemaBase(SchemaBase):
    """Input models: unknown fields are rejected."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True, extra="forbid")


class PageMeta(SchemaBase):
    total: int = Field(description="Total matching records across all pages.")
    page: int
    page_size: int
    pages: int
    has_next: bool
    has_previous: bool


class PageResponse(SchemaBase, Generic[T]):
    """Standard envelope for every paginated collection."""

    items: list[T]
    meta: PageMeta

    @classmethod
    def from_page(cls, page: Page[Any], items: list[T]) -> PageResponse[T]:
        return cls(
            items=items,
            meta=PageMeta(
                total=page.total,
                page=page.page,
                page_size=page.page_size,
                pages=page.pages,
                has_next=page.has_next,
                has_previous=page.has_previous,
            ),
        )


class ProblemDetail(SchemaBase):
    """RFC 9457 error body (ADR-0021). Documented so it appears in OpenAPI."""

    type: str = Field(description="URI identifying the problem type.")
    title: str
    status: int
    detail: str
    instance: str | None = None
    code: str = Field(description="Stable machine-readable error code.")
    errors: list[dict[str, Any]] | None = Field(
        default=None, description="Field-level validation failures, when applicable."
    )


class MessageResponse(SchemaBase):
    """Generic acknowledgement for operations with no resource to return."""

    message: str
    detail: str | None = None


class CountResponse(SchemaBase):
    count: int


class IdResponse(SchemaBase):
    id: str


class HealthComponent(SchemaBase):
    name: str
    status: str = Field(description="'up' | 'down' | 'degraded' | 'disabled'")
    detail: str | None = None
    latency_ms: float | None = None


class HealthResponse(SchemaBase):
    status: str = Field(description="'healthy' | 'degraded' | 'unhealthy'")
    version: str
    environment: str
    uptime_seconds: float
    timestamp: datetime
    components: list[HealthComponent] = Field(default_factory=list)


class TimeRange(SchemaBase):
    start: datetime
    end: datetime


def slugify(value: str, *, max_length: int = 160) -> str:
    """Convert arbitrary text to a URL-safe slug.

    Collision handling is the caller's job — see ``LabService._unique_slug``.
    """
    slug = _SLUG_RE.sub("-", value.strip().lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return (slug or "untitled")[:max_length].rstrip("-")
