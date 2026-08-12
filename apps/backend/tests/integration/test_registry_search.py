# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Registry search, including the case that matters most: being offline.

CyberForge is local-first and expected to run on a disconnected machine. A
search feature that renders an error page there would be worse than not having
one, so "cannot reach the registry" is a normal answer with a normal shape —
the same choice `EngineInfo(available=False)` makes for a missing Docker daemon
(ADR-0008).

`respx` intercepts at the transport layer, so the SSRF guard and its pinned
client still run: these exercise the production path rather than a stub.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx

from app.core.cache import InMemoryCache
from app.services.registry_service import RegistryService

pytestmark = pytest.mark.asyncio

SEARCH = "https://hub.docker.com/v2/search/repositories"
TAGS = "https://hub.docker.com/v2/repositories/library/nginx/tags"


def _service(settings: Any) -> RegistryService:
    return RegistryService(InMemoryCache(), settings)


@respx.mock
async def test_results_are_returned_and_ranked(settings: Any) -> None:
    respx.get(url__startswith=SEARCH).mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"repo_name": "someone/nginx", "star_count": 900, "is_official": False},
                    {"repo_name": "nginx", "star_count": 20, "is_official": True},
                    {"repo_name": "other/nginx", "star_count": 5000, "is_official": False},
                ]
            },
        )
    )

    answer = await _service(settings).search("nginx")

    assert answer["reachable"] is True
    # Official first even with far fewer stars — it is what an author wants —
    # then by popularity.
    assert [item["name"] for item in answer["results"]] == [
        "nginx",
        "other/nginx",
        "someone/nginx",
    ]


@respx.mock
async def test_being_offline_is_a_normal_answer(settings: Any) -> None:
    """The important one. No exception, no 5xx — an empty, honest result."""
    respx.get(url__startswith=SEARCH).mock(side_effect=httpx.ConnectError("no route to host"))

    answer = await _service(settings).search("nginx")

    assert answer == {"results": [], "reachable": False}


@respx.mock
async def test_a_registry_error_is_also_not_fatal(settings: Any) -> None:
    respx.get(url__startswith=SEARCH).mock(return_value=httpx.Response(503))

    assert await _service(settings).search("nginx") == {"results": [], "reachable": False}


@respx.mock
async def test_an_unreachable_registry_is_not_cached(settings: Any) -> None:
    """An outage must not persist as an empty result for the cache lifetime."""
    route = respx.get(url__startswith=SEARCH).mock(side_effect=httpx.ConnectError("down"))
    service = _service(settings)

    await service.search("nginx")
    await service.search("nginx")

    assert route.call_count == 2


@respx.mock
async def test_a_successful_search_is_cached(settings: Any) -> None:
    route = respx.get(url__startswith=SEARCH).mock(
        return_value=httpx.Response(200, json={"results": [{"repo_name": "nginx"}]})
    )
    service = _service(settings)

    await service.search("nginx")
    await service.search("nginx")

    assert route.call_count == 1


async def test_an_empty_query_asks_nothing(settings: Any) -> None:
    assert await _service(settings).search("   ") == {"results": [], "reachable": True}


@respx.mock
async def test_a_bare_name_resolves_to_an_official_repository(settings: Any) -> None:
    """`alpine` means `library/alpine` to the registry API."""
    route = respx.get(url__startswith=TAGS).mock(
        return_value=httpx.Response(200, json={"results": [{"name": "1.27", "full_size": 1}]})
    )

    answer = await _service(settings).tags("nginx")

    assert route.called
    assert answer["reachable"] is True
    assert answer["tags"][0]["name"] == "1.27"


async def test_search_can_be_switched_off_entirely(settings: Any) -> None:
    """An air-gapped install should not make the call at all."""
    original = settings.registry_search_enabled
    settings.registry_search_enabled = False
    try:
        assert await _service(settings).search("nginx") == {"results": [], "reachable": False}
    finally:
        settings.registry_search_enabled = original
