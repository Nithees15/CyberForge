# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Cache abstraction with a Redis backend and an in-process fallback.

Redis is optional at runtime (ADR-0010). When ``CYBERFORGE_REDIS_OPTIONAL`` is
true and Redis cannot be reached, the application transparently degrades to
:class:`InMemoryCache`, which is correct for the single-worker local-first
deployment target. Multi-worker deployments must run Redis — the deployment
guide says so explicitly.

``redis.asyncio`` is imported lazily so an installation that never touches Redis
does not pay its import cost or memory.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import time
from typing import Any, Protocol, runtime_checkable

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@runtime_checkable
class CacheBackend(Protocol):
    """Minimal async cache contract used across the application."""

    async def get(self, key: str) -> str | None: ...

    async def set(self, key: str, value: str, ttl: int | None = None) -> None: ...

    async def delete(self, *keys: str) -> int: ...

    async def delete_pattern(self, pattern: str) -> int: ...

    async def incr(self, key: str, amount: int = 1, ttl: int | None = None) -> int: ...

    async def ttl(self, key: str) -> int: ...

    async def ping(self) -> bool: ...

    async def close(self) -> None: ...


class InMemoryCache:
    """Process-local cache with TTL semantics.

    Expiry is lazy (checked on read) plus an opportunistic sweep, so there is no
    background task — an idle server does no work at all.
    """

    __slots__ = ("_data", "_last_sweep", "_lock")

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float | None]] = {}
        self._lock = asyncio.Lock()
        self._last_sweep = time.monotonic()

    def _expired(self, expires_at: float | None) -> bool:
        return expires_at is not None and expires_at <= time.monotonic()

    def _maybe_sweep(self) -> None:
        now = time.monotonic()
        if now - self._last_sweep < 60:
            return
        self._last_sweep = now
        for key in [k for k, (_, exp) in self._data.items() if self._expired(exp)]:
            self._data.pop(key, None)

    async def get(self, key: str) -> str | None:
        async with self._lock:
            self._maybe_sweep()
            entry = self._data.get(key)
            if entry is None:
                return None
            value, expires_at = entry
            if self._expired(expires_at):
                self._data.pop(key, None)
                return None
            return value

    async def set(self, key: str, value: str, ttl: int | None = None) -> None:
        async with self._lock:
            expires_at = time.monotonic() + ttl if ttl else None
            self._data[key] = (value, expires_at)

    async def delete(self, *keys: str) -> int:
        async with self._lock:
            return sum(1 for key in keys if self._data.pop(key, None) is not None)

    async def delete_pattern(self, pattern: str) -> int:
        async with self._lock:
            matched = [k for k in self._data if fnmatch.fnmatchcase(k, pattern)]
            for key in matched:
                self._data.pop(key, None)
            return len(matched)

    async def incr(self, key: str, amount: int = 1, ttl: int | None = None) -> int:
        async with self._lock:
            entry = self._data.get(key)
            current = 0
            expires_at: float | None = time.monotonic() + ttl if ttl else None
            if entry is not None and not self._expired(entry[1]):
                current = int(entry[0])
                expires_at = entry[1]  # preserve the original window
            new_value = current + amount
            self._data[key] = (str(new_value), expires_at)
            return new_value

    async def ttl(self, key: str) -> int:
        async with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return -2  # key does not exist (Redis convention)
            _, expires_at = entry
            if expires_at is None:
                return -1  # no expiry
            remaining = int(expires_at - time.monotonic())
            return max(remaining, 0)

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        async with self._lock:
            self._data.clear()


class RedisCache:
    """Redis-backed cache. The client is created lazily on first use."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._client: Any = None

    async def _get_client(self) -> Any:
        if self._client is None:
            from redis.asyncio import Redis  # noqa: PLC0415 — lazy by design

            self._client = Redis.from_url(
                self._url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
                health_check_interval=30,
                max_connections=10,
            )
        return self._client

    async def get(self, key: str) -> str | None:
        client = await self._get_client()
        return await client.get(key)  # type: ignore[no-any-return]

    async def set(self, key: str, value: str, ttl: int | None = None) -> None:
        client = await self._get_client()
        await client.set(key, value, ex=ttl)

    async def delete(self, *keys: str) -> int:
        if not keys:
            return 0
        client = await self._get_client()
        return int(await client.delete(*keys))

    async def delete_pattern(self, pattern: str) -> int:
        client = await self._get_client()
        removed = 0
        # SCAN rather than KEYS so a large keyspace never blocks the server.
        async for key in client.scan_iter(match=pattern, count=200):
            removed += int(await client.delete(key))
        return removed

    async def incr(self, key: str, amount: int = 1, ttl: int | None = None) -> int:
        client = await self._get_client()
        pipe = client.pipeline()
        pipe.incrby(key, amount)
        if ttl:
            # Only set the TTL when the key is new, so the window doesn't slide.
            pipe.expire(key, ttl, nx=True)
        results = await pipe.execute()
        return int(results[0])

    async def ttl(self, key: str) -> int:
        client = await self._get_client()
        return int(await client.ttl(key))

    async def ping(self) -> bool:
        client = await self._get_client()
        return bool(await client.ping())

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


class CacheManager:
    """Owns the active backend and performs the Redis→memory fallback once."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._backend: CacheBackend | None = None
        self._using_fallback = False

    @property
    def using_fallback(self) -> bool:
        return self._using_fallback

    @property
    def backend_name(self) -> str:
        return "memory" if self._using_fallback or self._backend is None else "redis"

    async def initialize(self) -> CacheBackend:
        """Select a backend. Called once during application startup."""
        if self._backend is not None:
            return self._backend

        redis_cache = RedisCache(self._settings.redis_url)
        try:
            await asyncio.wait_for(redis_cache.ping(), timeout=2.0)
        except Exception as exc:
            await redis_cache.close()
            if not self._settings.redis_optional:
                raise
            logger.warning(
                "redis_unavailable_using_memory_cache",
                error=str(exc),
                url=self._settings.redis_url,
                hint="Set CYBERFORGE_REDIS_OPTIONAL=false to make Redis mandatory.",
            )
            self._backend = InMemoryCache()
            self._using_fallback = True
        else:
            logger.info("redis_connected", url=self._settings.redis_url)
            self._backend = redis_cache
        return self._backend

    def get_backend(self) -> CacheBackend:
        """Return the active backend, defaulting to memory if not initialised."""
        if self._backend is None:
            self._backend = InMemoryCache()
            self._using_fallback = True
        return self._backend

    async def close(self) -> None:
        if self._backend is not None:
            await self._backend.close()
            self._backend = None

    # ------------------------------------------------------------- JSON helpers
    async def get_json(self, key: str) -> Any | None:
        raw = await self.get_backend().get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("cache_corrupt_json_discarded", key=key)
            await self.get_backend().delete(key)
            return None

    async def set_json(self, key: str, value: Any, ttl: int | None = None) -> None:
        await self.get_backend().set(key, json.dumps(value, default=str), ttl)

    async def invalidate(self, *patterns: str) -> int:
        backend = self.get_backend()
        return sum([await backend.delete_pattern(p) for p in patterns])


cache_manager = CacheManager()


def get_cache() -> CacheBackend:
    """FastAPI dependency returning the active cache backend."""
    return cache_manager.get_backend()
