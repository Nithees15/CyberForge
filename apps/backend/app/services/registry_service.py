# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Search a public image registry.

Authoring a lab means naming an image, and until now that meant knowing the
reference by heart and typing it into a free-text box — with a typo only
surfacing later as a failed pull at start time. Searching from inside the
product turns that into picking from a list.

Three things this deliberately does:

* **Goes through the SSRF guard.** The registry host comes from configuration
  rather than a user, so the risk is lower than a webhook URL, but every
  outbound fetch in this codebase goes through `net_guard` and this is not the
  place to make an exception.
* **Degrades rather than fails.** CyberForge is local-first and expected to run
  offline. An unreachable registry returns ``reachable: false`` with an empty
  list, mirroring how `EngineInfo(available=False)` reports a missing Docker
  daemon (ADR-0008) — not a 502 that renders as a broken page.
* **Caches.** Results change on the timescale of days; the same query typed
  twice in a session should cost one request.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from app.core.cache import CacheBackend
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.net_guard import BlockedAddressError, check_outbound_url, guarded_client

logger = get_logger(__name__)

_CACHE_PREFIX = "registry:"


class RegistryService:
    """Read-only queries against a public registry's search API."""

    def __init__(self, cache: CacheBackend, settings: Settings | None = None) -> None:
        self.cache = cache
        self.settings = settings or get_settings()

    async def search(self, query: str, *, limit: int = 25) -> dict[str, Any]:
        """Images matching ``query``.

        Returns ``{"results": [...], "reachable": bool}``. A caller that cannot
        reach the registry still gets a well-formed answer.
        """
        query = query.strip()
        if not query:
            return {"results": [], "reachable": True}

        cache_key = f"{_CACHE_PREFIX}search:{query.lower()}:{limit}"
        cached = await self.cache.get(cache_key)
        if cached is not None:
            return dict(json.loads(cached))

        url = (
            f"{self.settings.registry_search_url.rstrip('/')}"
            f"/v2/search/repositories?query={httpx.QueryParams({'q': query})['q']}"
            f"&page_size={limit}"
        )
        payload = await self._fetch(url)
        if payload is None:
            # Not cached: an outage should not persist as an empty result.
            return {"results": [], "reachable": False}

        results = [
            {
                "name": item.get("repo_name") or item.get("name") or "",
                "description": (item.get("short_description") or "").strip() or None,
                "stars": int(item.get("star_count") or 0),
                "official": bool(item.get("is_official")),
                "automated": bool(item.get("is_automated")),
            }
            for item in payload.get("results", [])
            if item.get("repo_name") or item.get("name")
        ]
        # Official images first, then by popularity — the order an author wants.
        results.sort(key=lambda item: (not bool(item["official"]), -int(item["stars"] or 0)))

        answer = {"results": results, "reachable": True}
        await self.cache.set(
            cache_key, json.dumps(answer), ttl=self.settings.registry_search_cache_ttl_seconds
        )
        return answer

    async def tags(self, repository: str, *, limit: int = 50) -> dict[str, Any]:
        """Tags available for a repository.

        A bare repository name is an official image, which lives under
        ``library/`` in the registry API.
        """
        repository = repository.strip().strip("/")
        if not repository:
            return {"tags": [], "reachable": True}
        if "/" not in repository:
            repository = f"library/{repository}"

        cache_key = f"{_CACHE_PREFIX}tags:{repository.lower()}:{limit}"
        cached = await self.cache.get(cache_key)
        if cached is not None:
            return dict(json.loads(cached))

        url = (
            f"{self.settings.registry_search_url.rstrip('/')}"
            f"/v2/repositories/{repository}/tags?page_size={limit}&ordering=last_updated"
        )
        payload = await self._fetch(url)
        if payload is None:
            return {"tags": [], "reachable": False}

        tags = [
            {
                "name": item.get("name") or "",
                "size_bytes": int(item.get("full_size") or 0),
                "last_updated": item.get("last_updated"),
            }
            for item in payload.get("results", [])
            if item.get("name")
        ]
        answer = {"tags": tags, "reachable": True}
        await self.cache.set(
            cache_key, json.dumps(answer), ttl=self.settings.registry_search_cache_ttl_seconds
        )
        return answer

    async def _fetch(self, url: str) -> dict[str, Any] | None:
        """One guarded GET. ``None`` means "could not reach it", never an error."""
        if not self.settings.registry_search_enabled:
            return None
        try:
            target = check_outbound_url(url, settings=self.settings)
        except BlockedAddressError:
            # Configuration pointing at a private address is an operator choice
            # worth logging, not an exception to surface to the browser.
            logger.warning("registry_search_blocked", url=url)
            return None

        try:
            async with guarded_client(
                target, timeout=self.settings.registry_search_timeout_seconds
            ) as client:
                response = await client.get(target.url)
                if response.status_code >= 400:
                    logger.info("registry_search_failed", status=response.status_code)
                    return None
                return dict(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            # Offline is the expected case for a local-first platform.
            logger.info("registry_unreachable", error=str(exc))
            return None
