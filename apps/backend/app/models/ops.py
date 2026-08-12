# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Operational models: background jobs, webhooks and image scans."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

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
    utcnow,
)


class Job(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A unit of deferred work.

    Deliberately database-backed rather than Celery/Redis. CyberForge's hard
    dependency is PostgreSQL alone (ADR-0010); adding a broker would make the
    background system the *only* thing forcing Redis to be mandatory. Postgres
    ``SELECT ... FOR UPDATE SKIP LOCKED`` gives correct multi-worker claiming
    without one, at a scale this platform will never exceed.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        # The claim query: pending jobs whose time has come, oldest first.
        sa.Index("ix_jobs_claim", "status", "run_after", "priority"),
        sa.Index("ix_jobs_kind_status", "kind", "status"),
        sa.Index("ix_jobs_dedupe", "dedupe_key"),
        sa.CheckConstraint("attempts >= 0", name="attempts_non_negative"),
    )

    kind: Mapped[str] = mapped_column(sa.String(64), nullable=False, index=True)
    #: pending | running | succeeded | failed | dead | cancelled
    status: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="pending", server_default="pending", index=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    #: Lower runs first.
    priority: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=100, server_default="100"
    )
    run_after: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False, default=utcnow)

    attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=3, server_default="3"
    )

    #: Collapses duplicate work — a second "snapshot lab X" enqueued while one
    #: is pending is dropped rather than queued twice.
    dedupe_key: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)

    #: Set while a worker holds the job, so a crashed worker's jobs can be
    #: reclaimed once the lease expires.
    locked_by: Mapped[str | None] = mapped_column(sa.String(120), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        TimestampTZ, nullable=True, index=True
    )
    #: Overrides ``jobs_lease_seconds`` for this job alone. Null means the
    #: global default, which is what almost every job wants.
    #:
    #: An image build can legitimately run for twenty minutes. Under a single
    #: global lease the choice was between reclaiming long jobs mid-flight — a
    #: second worker starting a duplicate build — or stretching every job's
    #: crash-recovery window to the slowest one. Neither is acceptable, so the
    #: lease belongs to the job rather than to the queue (ADR-0053).
    lease_seconds: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    last_error: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    result: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    #: Who asked for it, for the audit trail.
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    #: Correlates a job's logs with the request that enqueued it.
    request_id: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)

    @property
    def is_terminal(self) -> bool:
        return self.status in {"succeeded", "dead", "cancelled"}

    @property
    def can_retry(self) -> bool:
        return self.attempts < self.max_attempts


class Webhook(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """An outbound HTTP subscription.

    The signing secret is what lets a receiver trust the payload; without it a
    webhook endpoint is an unauthenticated write surface for anyone who learns
    the URL.
    """

    __tablename__ = "webhooks"
    __table_args__ = (sa.Index("ix_webhooks_enabled", "enabled"),)

    name: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    url: Mapped[str] = mapped_column(sa.String(1000), nullable=False)
    #: HMAC-SHA256 key, sent as `X-CyberForge-Signature: sha256=<hex>`.
    secret: Mapped[str] = mapped_column(sa.String(128), nullable=False)

    #: Event names, or ``["*"]`` for everything.
    events: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true()
    )
    headers: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    timeout_seconds: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=10, server_default="10"
    )
    max_attempts: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=5, server_default="5"
    )

    #: Consecutive failures. A webhook that keeps failing is auto-disabled so a
    #: dead endpoint does not generate unbounded retry work forever.
    consecutive_failures: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )
    disabled_reason: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    last_delivery_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    last_status_code: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    deliveries: Mapped[list[WebhookDelivery]] = relationship(
        back_populates="webhook", cascade="all, delete-orphan", lazy="noload"
    )


class WebhookDelivery(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One delivery attempt. Retained for debugging a receiver."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (sa.Index("ix_webhook_deliveries_hook_created", "webhook_id", "created_at"),)

    webhook_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("webhooks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event: Mapped[str] = mapped_column(sa.String(80), nullable=False, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    attempt: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=1, server_default="1")
    succeeded: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )
    status_code: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    #: Truncated: a receiver returning a megabyte of HTML must not bloat the table.
    response_body: Mapped[str | None] = mapped_column(sa.String(2000), nullable=True)
    error: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    webhook: Mapped[Webhook] = relationship(back_populates="deliveries")


class ImageScan(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Vulnerability scan result for a container image.

    Cached by image reference *and* digest: a tag moves, so a scan is only valid
    for the digest it ran against.
    """

    __tablename__ = "image_scans"
    __table_args__ = (
        sa.Index("ix_image_scans_reference", "reference"),
        sa.Index("ix_image_scans_digest", "digest"),
    )

    reference: Mapped[str] = mapped_column(sa.String(400), nullable=False)
    digest: Mapped[str | None] = mapped_column(sa.String(80), nullable=True)
    scanner: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default="trivy", server_default="trivy"
    )
    #: pending | running | completed | failed | unavailable
    status: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="pending", server_default="pending", index=True
    )
    status_message: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)

    critical_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )
    high_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )
    medium_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )
    low_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )
    unknown_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )

    #: Full scanner output, capped at the top findings to bound row size.
    vulnerabilities: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    scanned_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    @property
    def total_count(self) -> int:
        return (
            self.critical_count
            + self.high_count
            + self.medium_count
            + self.low_count
            + self.unknown_count
        )

    @property
    def worst_severity(self) -> str:
        if self.critical_count:
            return "critical"
        if self.high_count:
            return "high"
        if self.medium_count:
            return "medium"
        if self.low_count:
            return "low"
        return "none"


class ImageBuild(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A Dockerfile build, its log, and what it produced.

    Its own row rather than fields on :class:`Job`, for the same reason
    :class:`ImageScan` is: the *work* is a job, but the *artefact* outlives the
    job and is queried by different questions. "What did I build, and does the
    log still explain why it failed" is not "is there a pending job" (ADR-0053).

    ``log`` is appended in short transactions as the build streams. A build can
    run for twenty minutes and ``db_pool_size`` is 5 — holding one transaction
    open for its duration would take a fifth of the pool out of service.
    """

    __tablename__ = "image_builds"
    # `status` is not listed: `index=True` on the column already produces
    # `ix_image_builds_status`, and declaring it twice makes `create_all` fail.
    __table_args__ = (sa.Index("ix_image_builds_reference", "reference"),)

    #: The tag to apply, e.g. ``hello-flag:1``.
    reference: Mapped[str] = mapped_column(sa.String(400), nullable=False)
    dockerfile: Mapped[str] = mapped_column(sa.Text, nullable=False)
    #: Extra files to place beside the Dockerfile, as
    #: ``[{"path": "app/server.py", "content": "..."}]``. There is no directory
    #: context to upload — a path on the author's laptop is not on the server.
    build_context: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    build_args: Mapped[dict[str, str]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    #: queued | running | succeeded | failed | cancelled
    status: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="queued", server_default="queued", index=True
    )
    status_message: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)

    #: Appended as the build streams; tailed by byte offset from the API.
    log: Mapped[str] = mapped_column(sa.Text, nullable=False, default="", server_default="")

    image_id: Mapped[str | None] = mapped_column(sa.String(120), nullable=True)
    size_bytes: Mapped[int] = mapped_column(
        sa.BigInteger, nullable=False, default=0, server_default="0"
    )

    job_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    @property
    def is_terminal(self) -> bool:
        return self.status in {"succeeded", "failed", "cancelled"}

    @property
    def log_bytes(self) -> int:
        """Byte length of the log, which is what the tail endpoint offsets on."""
        return len(self.log.encode("utf-8"))
