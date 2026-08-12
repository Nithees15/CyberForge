# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Fixed-window rate limiting on top of the cache backend.

Limits are expressed as ``"<count>/<period>"`` strings (``"10/minute"``,
``"300/minute"``, ``"1000/hour"``). Three tiers are configured out of the box:

* ``default``  — every authenticated API request
* ``auth``     — login / refresh / register (brute-force protection)
* ``mutation`` — unsafe HTTP methods

Identity is the authenticated user id when available, otherwise the client IP.
Successful responses on auth endpoints reset the counter so a legitimate user is
never locked out by their own successful logins.

The fixed-window algorithm is chosen over a sliding log because it costs a single
``INCR`` per request and no per-request storage growth — the burst-at-the-boundary
imprecision is acceptable for abuse prevention at this scale.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from app.core.cache import CacheBackend, get_cache
from app.core.config import Settings, get_settings
from app.core.errors import RateLimitedError

_PERIOD_SECONDS: Final[dict[str, int]] = {
    "second": 1,
    "minute": 60,
    "hour": 3600,
    "day": 86400,
}

_LIMIT_RE: Final = re.compile(r"^\s*(\d+)\s*/\s*(second|minute|hour|day)s?\s*$", re.IGNORECASE)

KEY_PREFIX: Final = "ratelimit"


@dataclass(frozen=True, slots=True)
class RateLimit:
    """A parsed ``count/period`` limit."""

    count: int
    period_seconds: int

    @classmethod
    def parse(cls, expression: str) -> RateLimit:
        match = _LIMIT_RE.match(expression)
        if not match:
            raise ValueError(
                f"Invalid rate limit expression {expression!r}; expected e.g. '100/minute'"
            )
        count, period = match.groups()
        return cls(count=int(count), period_seconds=_PERIOD_SECONDS[period.lower()])

    def __str__(self) -> str:
        return f"{self.count}/{self.period_seconds}s"


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_after: int

    def headers(self) -> dict[str, str]:
        """Standard ``RateLimit-*`` response headers (IETF draft naming)."""
        return {
            "RateLimit-Limit": str(self.limit),
            "RateLimit-Remaining": str(max(self.remaining, 0)),
            "RateLimit-Reset": str(self.reset_after),
        }


class RateLimiter:
    """Evaluates limits against a :class:`CacheBackend`."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._tiers: dict[str, RateLimit] = {
            "default": RateLimit.parse(self._settings.rate_limit_default),
            "auth": RateLimit.parse(self._settings.rate_limit_auth),
            "mutation": RateLimit.parse(self._settings.rate_limit_mutation),
        }

    @property
    def enabled(self) -> bool:
        return self._settings.rate_limit_enabled

    def tier(self, name: str) -> RateLimit:
        return self._tiers.get(name, self._tiers["default"])

    def register_tier(self, name: str, expression: str) -> None:
        """Allow plugins to declare their own limit tiers."""
        self._tiers[name] = RateLimit.parse(expression)

    async def check(
        self,
        identity: str,
        *,
        tier: str = "default",
        cache: CacheBackend | None = None,
        cost: int = 1,
    ) -> RateLimitResult:
        """Consume ``cost`` units and report the outcome without raising."""
        limit = self.tier(tier)
        if not self.enabled:
            return RateLimitResult(True, limit.count, limit.count, limit.period_seconds)

        backend = cache or get_cache()
        key = f"{KEY_PREFIX}:{tier}:{identity}"
        try:
            used = await backend.incr(key, cost, ttl=limit.period_seconds)
            reset_after = await backend.ttl(key)
        except Exception:  # noqa: BLE001 — never fail a request because the cache is down
            return RateLimitResult(True, limit.count, limit.count, limit.period_seconds)

        if reset_after < 0:
            reset_after = limit.period_seconds

        return RateLimitResult(
            allowed=used <= limit.count,
            limit=limit.count,
            remaining=limit.count - used,
            reset_after=reset_after,
        )

    async def enforce(
        self,
        identity: str,
        *,
        tier: str = "default",
        cache: CacheBackend | None = None,
        cost: int = 1,
    ) -> RateLimitResult:
        """Consume units and raise :class:`RateLimitedError` when over budget."""
        result = await self.check(identity, tier=tier, cache=cache, cost=cost)
        if not result.allowed:
            raise RateLimitedError(
                f"Rate limit exceeded: {result.limit} requests per "
                f"{self.tier(tier).period_seconds}s. Retry in {result.reset_after}s.",
                retry_after=result.reset_after,
            )
        return result

    async def reset(
        self, identity: str, *, tier: str = "default", cache: CacheBackend | None = None
    ) -> None:
        """Clear a counter — called after a successful login."""
        backend = cache or get_cache()
        await backend.delete(f"{KEY_PREFIX}:{tier}:{identity}")


rate_limiter = RateLimiter()


def get_rate_limiter() -> RateLimiter:
    return rate_limiter
