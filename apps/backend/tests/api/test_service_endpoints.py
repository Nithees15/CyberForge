# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""A service only advertises a link when one would actually work.

Reachability is not "a host port is set". Docker accepts a published port on an
`internal` network and then never routes it (ADR-0033), so a link offered on
that basis leads nowhere — the same silent failure the start-time guard exists
to prevent, reintroduced in the UI.

Deciding it server-side keeps one implementation of the rule. These tests pin
each of the three conditions separately, because getting any one of them wrong
produces a link that looks fine and does nothing.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.lab import Lab, LabService
from app.models.user import User
from app.services.lab_service import _service_endpoints

pytestmark = pytest.mark.asyncio


def _lab(networks_spec: list[dict] | None = None) -> Lab:
    return Lab(slug="s", name="S", status="running", networks_spec=networks_spec or [])


def _service(**overrides) -> LabService:
    fields = {
        "name": "web",
        "image": "busybox:1.37",
        "state": "running",
        "networks": ["labnet"],
        "ports": [{"container": 80, "host": 18080, "protocol": "tcp"}],
    }
    fields.update(overrides)
    return LabService(**fields)


async def test_a_running_service_on_a_routed_network_is_reachable(
    session: AsyncSession, admin_user: User
) -> None:
    endpoints = _service_endpoints(_service(), _lab([{"name": "labnet", "internal": False}]))

    assert len(endpoints) == 1
    assert endpoints[0]["url"] == "http://localhost:18080"
    assert endpoints[0]["container_port"] == 80


async def test_an_isolated_network_offers_nothing(session: AsyncSession) -> None:
    """The whole point. Docker would accept this mapping and never route it."""
    assert _service_endpoints(_service(), _lab([{"name": "labnet", "internal": True}])) == []


async def test_an_undeclared_network_is_treated_as_isolated(session: AsyncSession) -> None:
    """Isolated is the platform default, so silence is not consent."""
    assert _service_endpoints(_service(), _lab([])) == []


async def test_a_stopped_service_offers_nothing(session: AsyncSession) -> None:
    """A mapping on a container that is not running answers nothing."""
    endpoints = _service_endpoints(
        _service(state="stopped"), _lab([{"name": "labnet", "internal": False}])
    )

    assert endpoints == []


async def test_a_container_only_port_offers_nothing(session: AsyncSession) -> None:
    endpoints = _service_endpoints(
        _service(ports=[{"container": 80}]), _lab([{"name": "labnet", "internal": False}])
    )

    assert endpoints == []


async def test_one_isolated_network_is_enough_to_disqualify(session: AsyncSession) -> None:
    """A service on two networks is only reachable if *every* one is routed —
    a single internal attachment is enough for Docker to drop the mapping."""
    endpoints = _service_endpoints(
        _service(networks=["dmz", "secret"]),
        _lab([{"name": "dmz", "internal": False}, {"name": "secret", "internal": True}]),
    )

    assert endpoints == []


async def test_non_tcp_ports_are_not_offered(session: AsyncSession) -> None:
    """A UDP mapping is not something a browser can open."""
    endpoints = _service_endpoints(
        _service(ports=[{"container": 53, "host": 15353, "protocol": "udp"}]),
        _lab([{"name": "labnet", "internal": False}]),
    )

    assert endpoints == []
