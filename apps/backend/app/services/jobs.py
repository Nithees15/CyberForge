# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""PostgreSQL-backed background job queue.

**Why not Celery/RQ/Dramatiq.** All of them require a broker, which would make
Redis a hard dependency — and CyberForge's whole degradation story is that
PostgreSQL is the *only* thing it cannot run without (ADR-0010). Adding a broker
solely for background work would be the single thing forcing another service to
be mandatory.

``SELECT ... FOR UPDATE SKIP LOCKED`` gives correct multi-worker claiming with
no broker, and comfortably handles the throughput a single-machine lab platform
generates. If that ever stops being true, the ``JobQueue`` interface is the
seam to swap behind.

Correctness properties:

* **At-least-once delivery.** A worker that crashes mid-job releases its lease
  and the job is retried. Handlers must therefore be idempotent, and the ones
  here are.
* **Lease-based recovery.** A claimed job carries an expiry; a job whose lease
  has lapsed is reclaimable, so a killed worker does not strand work.
* **Bounded retries with backoff**, then a terminal ``dead`` state rather than
  infinite churn.
* **Deduplication.** A ``dedupe_key`` collapses "snapshot lab X" enqueued twice
  while one is still pending.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import traceback
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.db.base import utcnow
from app.db.session import session_scope
from app.models.ops import Job

logger = get_logger(__name__)

#: A handler receives the session and the payload, and returns a result dict
#: recorded on the job row.
JobHandler = Callable[[AsyncSession, dict[str, Any]], Awaitable[dict[str, Any]]]

_HANDLERS: dict[str, JobHandler] = {}


def register_handler(kind: str) -> Callable[[JobHandler], JobHandler]:
    """Register a handler for a job kind."""

    def decorator(handler: JobHandler) -> JobHandler:
        if kind in _HANDLERS:
            raise RuntimeError(f"A handler for job kind '{kind}' is already registered")
        _HANDLERS[kind] = handler
        return handler

    return decorator


def registered_kinds() -> list[str]:
    return sorted(_HANDLERS)


def _backoff_seconds(attempt: int) -> int:
    """Exponential backoff, capped. 10s, 40s, 90s, 160s, … up to 10 minutes."""
    return min(10 * attempt * attempt, 600)


async def enqueue(
    session: AsyncSession,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    run_after_seconds: float = 0,
    priority: int = 100,
    max_attempts: int = 3,
    dedupe_key: str | None = None,
    lease_seconds: int | None = None,
    requested_by_id: uuid.UUID | None = None,
    request_id: str | None = None,
) -> Job | None:
    """Enqueue a job. Returns ``None`` when deduplicated.

    Does **not** commit — the job is written in the caller's transaction, so a
    job is never enqueued for work that then rolls back.
    """
    if kind not in _HANDLERS:
        raise ValueError(f"No handler registered for job kind '{kind}'")

    if dedupe_key:
        existing = await session.execute(
            sa.select(Job.id)
            .where(
                Job.dedupe_key == dedupe_key,
                Job.status.in_(["pending", "running"]),
            )
            .limit(1)
        )
        if existing.first() is not None:
            logger.debug("job_deduplicated", kind=kind, dedupe_key=dedupe_key)
            return None

    job = Job(
        kind=kind,
        payload=payload or {},
        priority=priority,
        max_attempts=max_attempts,
        dedupe_key=dedupe_key,
        lease_seconds=lease_seconds,
        run_after=utcnow() + timedelta(seconds=run_after_seconds),
        requested_by_id=requested_by_id,
        request_id=request_id,
    )
    session.add(job)
    await session.flush()
    logger.debug("job_enqueued", kind=kind, job_id=str(job.id))
    return job


class JobWorker:
    """Claims and executes jobs.

    Safe to run in several processes at once: claiming uses ``FOR UPDATE SKIP
    LOCKED`` so two workers never take the same job.
    """

    def __init__(self, settings: Settings | None = None, *, name: str | None = None) -> None:
        self._settings = settings or get_settings()
        self._name = name or f"{socket.gethostname()}:{uuid.uuid4().hex[:8]}"
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self.processed = 0
        self.failed = 0

    @property
    def name(self) -> str:
        return self._name

    @property
    def is_running(self) -> bool:
        return self._running

    async def _claim(self, session: AsyncSession, limit: int) -> list[Job]:
        """Atomically claim up to ``limit`` runnable jobs."""
        now = utcnow()

        statement = (
            sa.select(Job)
            .where(
                sa.or_(
                    sa.and_(Job.status == "pending", Job.run_after <= now),
                    # Reclaim jobs whose worker died mid-flight.
                    sa.and_(
                        Job.status == "running",
                        Job.lease_expires_at.is_not(None),
                        Job.lease_expires_at < now,
                    ),
                )
            )
            .order_by(Job.priority, Job.run_after)
            .limit(limit)
        )
        # SKIP LOCKED is PostgreSQL/MySQL only; SQLite (tests) runs
        # single-worker so plain selection is correct there.
        if session.bind is not None and session.bind.dialect.name in {"postgresql", "mysql"}:
            statement = statement.with_for_update(skip_locked=True)

        result = await session.execute(statement)
        jobs = list(result.unique().scalars().all())

        for job in jobs:
            job.status = "running"
            job.locked_by = self._name
            job.locked_at = now
            # Per job, not per queue. A build legitimately runs for twenty
            # minutes; under one global lease the only options were reclaiming
            # it mid-flight — a second worker starting a duplicate build — or
            # stretching every job's crash-recovery window to the slowest
            # one (ADR-0053).
            job.lease_expires_at = now + timedelta(
                seconds=job.lease_seconds or self._settings.jobs_lease_seconds
            )
            job.attempts += 1
            job.started_at = now
        await session.flush()
        return jobs

    async def _execute(self, session: AsyncSession, job: Job) -> None:
        handler = _HANDLERS.get(job.kind)
        if handler is None:
            job.status = "dead"
            job.last_error = f"No handler registered for kind '{job.kind}'"
            job.finished_at = utcnow()
            logger.error("job_no_handler", kind=job.kind, job_id=str(job.id))
            return

        started = utcnow()
        try:
            result = await handler(session, job.payload)
            job.status = "succeeded"
            job.result = result or {}
            job.last_error = None
            self.processed += 1
            logger.info("job_succeeded", kind=job.kind, job_id=str(job.id))
        except Exception as exc:  # noqa: BLE001 — a bad job must not kill the worker
            self.failed += 1
            job.last_error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-2000:]}"
            if job.can_retry:
                delay = _backoff_seconds(job.attempts)
                job.status = "pending"
                job.run_after = utcnow() + timedelta(seconds=delay)
                job.locked_by = None
                job.lease_expires_at = None
                logger.warning(
                    "job_failed_will_retry",
                    kind=job.kind,
                    job_id=str(job.id),
                    attempt=job.attempts,
                    retry_in_seconds=delay,
                    error=str(exc),
                )
            else:
                # Dead-letter: keep the row for inspection rather than deleting
                # evidence of a repeated failure.
                job.status = "dead"
                logger.error(
                    "job_dead",
                    kind=job.kind,
                    job_id=str(job.id),
                    attempts=job.attempts,
                    error=str(exc),
                )
        finally:
            job.finished_at = utcnow()
            job.duration_ms = int((job.finished_at - started).total_seconds() * 1000)

    async def run_once(self, limit: int | None = None) -> int:
        """Claim and run one batch. Returns how many jobs were executed."""
        batch = limit or self._settings.jobs_batch_size
        async with session_scope() as session:
            jobs = await self._claim(session, batch)
            if not jobs:
                return 0

        executed = 0
        for job in jobs:
            # A fresh session per job, so one job's failure cannot roll back
            # another's work.
            async with session_scope() as session:
                fresh = await session.get(Job, job.id)
                if fresh is None:
                    continue
                await self._execute(session, fresh)
                executed += 1
        return executed

    async def _loop(self) -> None:
        interval = max(self._settings.jobs_poll_interval_seconds, 0.25)
        logger.info("job_worker_started", worker=self._name, kinds=len(_HANDLERS))
        while self._running:
            try:
                executed = await self.run_once()
                # Poll immediately when the queue was full, so a burst drains
                # quickly instead of one batch per interval.
                await asyncio.sleep(0 if executed else interval)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — the loop must survive anything
                logger.error("job_worker_iteration_failed", error=str(exc))
                await asyncio.sleep(interval)
        logger.info("job_worker_stopped", worker=self._name, processed=self.processed)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None


_worker: JobWorker | None = None


def get_worker() -> JobWorker:
    global _worker  # noqa: PLW0603 — application-scoped singleton
    if _worker is None:
        _worker = JobWorker()
    return _worker


async def stop_worker() -> None:
    global _worker  # noqa: PLW0603
    if _worker is not None:
        await _worker.stop()
        _worker = None


async def purge_old_jobs(session: AsyncSession, *, hours: int) -> int:
    """Delete terminal jobs older than ``hours``. Dead jobs are kept longer."""
    cutoff = utcnow() - timedelta(hours=hours)
    result = await session.execute(
        sa.delete(Job).where(
            Job.status.in_(["succeeded", "cancelled"]),
            Job.finished_at.is_not(None),
            Job.finished_at < cutoff,
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)


async def queue_stats(session: AsyncSession) -> dict[str, int]:
    result = await session.execute(sa.select(Job.status, sa.func.count()).group_by(Job.status))
    counts = {str(status): int(count) for status, count in result.all()}
    return {
        status: counts.get(status, 0)
        for status in ("pending", "running", "succeeded", "failed", "dead", "cancelled")
    }
