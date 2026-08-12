# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Async engine, session factory and the FastAPI session dependency.

Connection-pool sizing is deliberately small (5 + 5 overflow) — this is a
local-first single-operator platform and idle memory matters more than peak
concurrency (ADR-0025).

The engine is created lazily on first use so that importing the app (for example
to generate the OpenAPI schema, or in a unit test) never opens a socket.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from starlette.requests import Request

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _json_serializer(value: Any) -> str:
    """Serialise JSON/JSONB column values.

    ``default=str`` matters: several JSON columns legitimately hold datetimes,
    UUIDs and enums (snapshot manifests, audit context, lab config). The stdlib
    encoder rejects those, which would surface as an opaque ``StatementError``
    at flush time rather than at the call site. Coercing them to their string
    form is both correct for storage and stable across dialects.
    """
    return json.dumps(value, default=str, separators=(",", ":"))


def _engine_kwargs(settings: Settings) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "echo": settings.db_echo,
        "future": True,
        "pool_pre_ping": True,
        "json_serializer": _json_serializer,
        "json_deserializer": json.loads,
    }
    url = settings.sqlalchemy_url
    if url.startswith("sqlite"):
        # SQLite (tests) has no real pool; NullPool avoids cross-loop reuse bugs.
        from sqlalchemy.pool import StaticPool  # noqa: PLC0415

        kwargs["poolclass"] = StaticPool
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs.update(
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_recycle=settings.db_pool_recycle_seconds,
            pool_timeout=30,
            connect_args={
                # asyncpg caches prepared statements per connection; disabling
                # the cache keeps the client compatible with PgBouncer in
                # transaction pooling mode and trims per-connection memory.
                "statement_cache_size": 0,
                "server_settings": {"application_name": settings.project_name},
            },
        )
    return kwargs


def get_engine(settings: Settings | None = None) -> AsyncEngine:
    """Return the process-wide async engine, creating it on first call."""
    global _engine  # noqa: PLW0603 — module-level singleton by design
    if _engine is None:
        settings = settings or get_settings()
        _engine = create_async_engine(settings.sqlalchemy_url, **_engine_kwargs(settings))
        logger.debug("db_engine_created", dialect=_engine.dialect.name)
    return _engine


def get_session_factory(settings: Settings | None = None) -> async_sessionmaker[AsyncSession]:
    """Return the process-wide session factory."""
    global _session_factory  # noqa: PLW0603
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(settings),
            class_=AsyncSession,
            expire_on_commit=False,  # objects stay usable after commit
            autoflush=False,
            autocommit=False,
        )
    return _session_factory


def configure_session_factory(factory: async_sessionmaker[AsyncSession]) -> None:
    """Override the factory — used by the test suite to inject SQLite."""
    global _session_factory  # noqa: PLW0603
    _session_factory = factory


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a request-scoped session.

    The session is committed when the handler returns normally and rolled back
    on any exception, so services never manage transactions themselves — a
    request is exactly one unit of work.

    The session is published on the request scope so ``UnitOfWorkMiddleware``
    can commit it *before* the response is sent. This exit code still commits as
    a backstop, but it must not be the only commit: FastAPI runs it outside the
    endpoint call, so on its own the client could see the response first.
    """
    factory = get_session_factory()
    session = factory()
    request.state.db = session
    try:
        yield session
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        logger.exception("db_transaction_rolled_back")
        raise
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Context manager for use outside the request cycle (CLI, startup tasks)."""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


async def check_database() -> bool:
    """Lightweight readiness probe."""
    from sqlalchemy import text  # noqa: PLC0415

    try:
        async with get_engine().connect() as connection:
            await connection.execute(text("SELECT 1"))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("db_health_check_failed", error=str(exc))
        return False


async def dispose_engine() -> None:
    """Close all pooled connections. Called on application shutdown."""
    global _engine, _session_factory  # noqa: PLW0603
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
        logger.debug("db_engine_disposed")
