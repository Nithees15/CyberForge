# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""The PostgreSQL-backed job queue.

Runs against SQLite here, which does not support ``FOR UPDATE SKIP LOCKED`` —
the claim query falls back to a plain ordered select on that dialect, so these
tests cover the queue's *semantics* (dedupe, backoff, retry ceiling, lease
expiry) rather than its cross-worker locking, which needs a real PostgreSQL.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.base import utcnow
from app.models.ops import Job
from app.services import jobs as jobs_module
from app.services.jobs import (
    JobWorker,
    enqueue,
    purge_old_jobs,
    queue_stats,
    register_handler,
    registered_kinds,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _isolate_handler_registry() -> Any:
    """Each test gets a clean registry so registrations do not leak."""
    original = dict(jobs_module._HANDLERS)
    yield
    jobs_module._HANDLERS.clear()
    jobs_module._HANDLERS.update(original)


# ------------------------------------------------------------------ enqueue


async def test_enqueue_requires_a_registered_handler(session: AsyncSession) -> None:
    """Fails fast at enqueue time rather than silently at execution time."""
    with pytest.raises(ValueError, match="No handler registered"):
        await enqueue(session, "does.not.exist", {})


async def test_enqueue_creates_a_pending_job(session: AsyncSession) -> None:
    register_handler("test.noop")(lambda s, p: {})

    job = await enqueue(session, "test.noop", {"a": 1})

    assert job is not None
    assert job.status == "pending"
    assert job.payload == {"a": 1}
    assert job.attempts == 0


async def test_dedupe_key_collapses_duplicates(session: AsyncSession) -> None:
    register_handler("test.noop")(lambda s, p: {})

    first = await enqueue(session, "test.noop", {}, dedupe_key="same")
    second = await enqueue(session, "test.noop", {}, dedupe_key="same")

    assert first is not None
    assert second is None, "a pending duplicate must be dropped, not queued twice"


async def test_dedupe_allows_a_new_job_once_the_previous_finished(
    session: AsyncSession,
) -> None:
    register_handler("test.noop")(lambda s, p: {})

    first = await enqueue(session, "test.noop", {}, dedupe_key="same")
    assert first is not None
    first.status = "succeeded"
    await session.flush()

    assert await enqueue(session, "test.noop", {}, dedupe_key="same") is not None


async def test_run_after_delays_execution(session: AsyncSession) -> None:
    register_handler("test.noop")(lambda s, p: {})

    job = await enqueue(session, "test.noop", {}, run_after_seconds=600)

    assert job is not None
    assert job.run_after > utcnow() + timedelta(seconds=500)


async def test_registered_kinds_is_sorted(session: AsyncSession) -> None:
    register_handler("test.zeta")(lambda s, p: {})
    register_handler("test.alpha")(lambda s, p: {})

    kinds = registered_kinds()
    assert kinds == sorted(kinds)
    assert {"test.alpha", "test.zeta"} <= set(kinds)


# ---------------------------------------------------------------- execution


async def test_worker_runs_a_job_and_records_the_result(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    calls: list[dict[str, Any]] = []

    @register_handler("test.record")
    async def _handler(db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
        calls.append(payload)
        return {"ok": True}

    await enqueue(session, "test.record", {"value": 42})
    await session.commit()

    processed = await JobWorker().run_once()

    assert processed == 1
    assert calls == [{"value": 42}]

    job = (await session.execute(sa.select(Job))).scalar_one()
    await session.refresh(job)
    assert job.status == "succeeded"
    assert job.result == {"ok": True}
    assert job.duration_ms is not None
    assert job.finished_at is not None


async def test_failure_is_retried_with_backoff(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    @register_handler("test.explode")
    async def _handler(db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("deliberate failure")

    await enqueue(session, "test.explode", {}, max_attempts=3)
    await session.commit()

    await JobWorker().run_once()

    job = (await session.execute(sa.select(Job))).scalar_one()
    await session.refresh(job)
    assert job.status == "pending", "a retryable failure returns to the queue"
    assert job.attempts == 1
    assert "deliberate failure" in (job.last_error or "")
    assert job.run_after > utcnow(), "the retry is delayed, not immediate"


async def test_job_dies_after_max_attempts(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    @register_handler("test.explode")
    async def _handler(db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("always fails")

    await enqueue(session, "test.explode", {}, max_attempts=1)
    await session.commit()

    await JobWorker().run_once()

    job = (await session.execute(sa.select(Job))).scalar_one()
    await session.refresh(job)
    assert job.status == "dead", "exhausted jobs land in the dead-letter state"
    assert job.attempts == 1


async def test_a_handler_that_vanished_kills_the_job(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """A job whose handler was removed must not retry forever."""
    register_handler("test.transient")(lambda s, p: {})
    await enqueue(session, "test.transient", {})
    await session.commit()

    del jobs_module._HANDLERS["test.transient"]
    await JobWorker().run_once()

    job = (await session.execute(sa.select(Job))).scalar_one()
    await session.refresh(job)
    assert job.status == "dead"


async def test_future_jobs_are_not_claimed(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    register_handler("test.noop")(lambda s, p: {})
    await enqueue(session, "test.noop", {}, run_after_seconds=3600)
    await session.commit()

    assert await JobWorker().run_once() == 0


async def test_expired_lease_is_reclaimed(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """A worker that crashed mid-job leaves it 'running' forever otherwise."""
    ran: list[str] = []

    @register_handler("test.reclaim")
    async def _handler(db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
        ran.append("yes")
        return {}

    job = await enqueue(session, "test.reclaim", {})
    assert job is not None
    job.status = "running"
    job.locked_by = "worker-that-died"
    job.lease_expires_at = utcnow() - timedelta(minutes=5)
    await session.commit()

    assert await JobWorker().run_once() == 1
    assert ran == ["yes"]


async def test_batch_limit_is_respected(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    register_handler("test.noop")(lambda s, p: {})
    for index in range(5):
        await enqueue(session, "test.noop", {"index": index})
    await session.commit()

    assert await JobWorker().run_once(limit=2) == 2


async def test_priority_orders_the_queue(
    session: AsyncSession, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    order: list[int] = []

    @register_handler("test.ordered")
    async def _handler(db: AsyncSession, payload: dict[str, Any]) -> dict[str, Any]:
        order.append(payload["priority"])
        return {}

    await enqueue(session, "test.ordered", {"priority": 300}, priority=300)
    await enqueue(session, "test.ordered", {"priority": 10}, priority=10)
    await session.commit()

    await JobWorker().run_once(limit=1)
    assert order == [10], "lower priority values run first"


# ------------------------------------------------------------------ helpers


async def test_queue_stats_reports_every_state(session: AsyncSession) -> None:
    register_handler("test.noop")(lambda s, p: {})
    await enqueue(session, "test.noop", {})
    await session.flush()

    stats = await queue_stats(session)
    assert set(stats) == {"pending", "running", "succeeded", "failed", "dead", "cancelled"}
    assert stats["pending"] == 1


async def test_purge_removes_only_finished_jobs(session: AsyncSession) -> None:
    register_handler("test.noop")(lambda s, p: {})

    old_done = await enqueue(session, "test.noop", {})
    still_pending = await enqueue(session, "test.noop", {}, dedupe_key="keep")
    assert old_done is not None and still_pending is not None

    old_done.status = "succeeded"
    old_done.finished_at = utcnow() - timedelta(days=30)
    await session.flush()

    removed = await purge_old_jobs(session, hours=1)

    assert removed == 1
    remaining = (await session.execute(sa.select(Job))).scalars().all()
    assert [j.id for j in remaining] == [still_pending.id]
