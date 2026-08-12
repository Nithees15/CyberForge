# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Exposure and the payload workbench.

Exposure opens a hole in the isolation default, so most of what is pinned is
that the hole is gated, time-boxed, reaped, and reverted on revoke — and that
the backend never joins a lab network to make it. The workbench sends from
inside the lab, so its tests are about that being safe and the request reaching
the right place.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ConflictError
from app.core.permissions import Permission, Role, permissions_for
from app.db.base import utcnow
from app.models.lab import Lab, LabService
from app.models.user import User
from app.services.exposure_service import ExposureService
from app.services.workbench_service import WorkbenchService, seed_payload_library

async_test = pytest.mark.asyncio


@pytest.fixture
def exposure_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "exposure_enabled", True, raising=False)


async def _running_lab(session: AsyncSession, owner: User) -> Lab:
    lab = Lab(
        slug=f"wb-{uuid.uuid4().hex[:8]}",
        name="Workbench lab",
        status="running",
        owner_id=owner.id,
        memory_limit_mb=256,
        networks_spec=[{"name": "labnet", "internal": True}],
    )
    session.add(lab)
    await session.flush()
    session.add(
        LabService(
            lab_id=lab.id,
            name="web",
            image="nginx:1.27-alpine",
            state="running",
            container_id="c-web",
            networks=["labnet"],
            position=0,
        )
    )
    session.add(
        LabService(
            lab_id=lab.id,
            name="player",
            image="alpine:3.20",
            state="running",
            container_id="c-player",
            networks=["labnet"],
            position=1,
        )
    )
    await session.commit()

    from app.repositories.lab import LabRepository

    loaded = await LabRepository(session).get_full(lab.id)
    assert loaded is not None
    return loaded


# ------------------------------------------------------------------- exposure


@async_test
async def test_exposure_is_disabled_by_default(session: AsyncSession, admin_user: User) -> None:
    lab = await _running_lab(session, admin_user)

    with pytest.raises(ConflictError) as caught:
        await ExposureService(session).create(
            lab,
            service_name="web",
            container_port=80,
            reason="testing",
            ttl_minutes=60,
            actor=admin_user,
        )

    assert caught.value.code == "exposure_disabled"


@async_test
async def test_managing_exposure_stops_at_instructor() -> None:
    """It opens a hole in isolation — an instructor's call, not a researcher's."""
    assert Permission.EXPOSURE_MANAGE not in permissions_for(Role.RESEARCHER)
    assert Permission.EXPOSURE_MANAGE in permissions_for(Role.INSTRUCTOR)


@async_test
async def test_exposure_publishes_a_port_on_a_routed_network(
    session: AsyncSession, admin_user: User, exposure_on: None
) -> None:
    """A routed network, never internal — an internal one would silently drop
    the published port, the exact ADR-0033 trap."""
    lab = await _running_lab(session, admin_user)

    exposure, restart = await ExposureService(session).create(
        lab,
        service_name="web",
        container_port=80,
        reason="demo",
        ttl_minutes=60,
        actor=admin_user,
    )

    assert exposure.host_port in range(21000, 21100)
    assert restart is True  # a published port is fixed at container-create time
    service = next(s for s in lab.services if s.name == "web")
    assert any(p.get("host") == exposure.host_port for p in service.ports)
    # The exposure network is declared non-internal.
    net = next(n for n in lab.networks_spec if n["name"] == exposure.network_name)
    assert net["internal"] is False


@async_test
async def test_the_exposure_network_is_never_the_main_network(
    session: AsyncSession, admin_user: User, exposure_on: None
) -> None:
    """The main `cyberforge` network carries Postgres, Redis and MinIO. The
    backend never joins a lab network and a lab is never put on that one."""
    lab = await _running_lab(session, admin_user)

    exposure, _ = await ExposureService(session).create(
        lab,
        service_name="web",
        container_port=80,
        reason="demo",
        ttl_minutes=60,
        actor=admin_user,
    )

    assert exposure.network_name != "cyberforge"
    assert exposure.network_name.startswith("cf-exposed")


@async_test
async def test_a_stopped_lab_cannot_be_exposed(
    session: AsyncSession, admin_user: User, exposure_on: None
) -> None:
    lab = await _running_lab(session, admin_user)
    lab.status = "stopped"

    with pytest.raises(ConflictError):
        await ExposureService(session).create(
            lab,
            service_name="web",
            container_port=80,
            reason="x",
            ttl_minutes=60,
            actor=admin_user,
        )


@async_test
async def test_a_service_cannot_be_exposed_twice(
    session: AsyncSession, admin_user: User, exposure_on: None
) -> None:
    lab = await _running_lab(session, admin_user)
    service = ExposureService(session)
    await service.create(
        lab,
        service_name="web",
        container_port=80,
        reason="first",
        ttl_minutes=60,
        actor=admin_user,
    )

    with pytest.raises(ConflictError) as caught:
        await service.create(
            lab,
            service_name="web",
            container_port=80,
            reason="second",
            ttl_minutes=60,
            actor=admin_user,
        )

    assert caught.value.code == "already_exposed"


@async_test
async def test_two_exposures_get_different_ports(
    session: AsyncSession, admin_user: User, exposure_on: None
) -> None:
    lab = await _running_lab(session, admin_user)
    service = ExposureService(session)

    first, _ = await service.create(
        lab, service_name="web", container_port=80, reason="a", ttl_minutes=60, actor=admin_user
    )
    second, _ = await service.create(
        lab, service_name="player", container_port=22, reason="b", ttl_minutes=60, actor=admin_user
    )

    assert first.host_port != second.host_port


@async_test
async def test_an_exposure_always_has_an_expiry(
    session: AsyncSession, admin_user: User, exposure_on: None
) -> None:
    """A time-boxed hole with no box is just a hole."""
    lab = await _running_lab(session, admin_user)

    exposure, _ = await ExposureService(session).create(
        lab, service_name="web", container_port=80, reason="x", ttl_minutes=30, actor=admin_user
    )

    assert exposure.expires_at is not None
    assert exposure.expires_at > utcnow()


@async_test
async def test_revoke_reverts_the_port(
    session: AsyncSession, admin_user: User, exposure_on: None
) -> None:
    lab = await _running_lab(session, admin_user)
    service = ExposureService(session)
    exposure, _ = await service.create(
        lab, service_name="web", container_port=80, reason="x", ttl_minutes=60, actor=admin_user
    )

    await service.revoke(exposure, reason="done", actor=admin_user)

    web = next(s for s in lab.services if s.name == "web")
    assert not any(p.get("host") == exposure.host_port for p in web.ports)
    assert exposure.status == "revoked"


@async_test
async def test_the_reaper_revokes_expired_exposures(
    session: AsyncSession, admin_user: User, exposure_on: None
) -> None:
    lab = await _running_lab(session, admin_user)
    service = ExposureService(session)
    exposure, _ = await service.create(
        lab, service_name="web", container_port=80, reason="x", ttl_minutes=60, actor=admin_user
    )
    exposure.expires_at = utcnow() - timedelta(minutes=1)
    await session.flush()

    reaped = await service.reap()

    assert reaped == 1
    await session.refresh(exposure)
    assert exposure.status == "expired"


@async_test
async def test_creating_an_exposure_is_audited(
    session: AsyncSession, admin_user: User, exposure_on: None
) -> None:
    import sqlalchemy as sa

    from app.models.audit import AuditLog

    lab = await _running_lab(session, admin_user)
    await ExposureService(session).create(
        lab, service_name="web", container_port=80, reason="x", ttl_minutes=60, actor=admin_user
    )
    await session.flush()

    entry = (
        await session.execute(
            sa.select(AuditLog).where(AuditLog.action == "exposure.created").limit(1)
        )
    ).scalar_one()

    assert entry.actor_id == admin_user.id


# ------------------------------------------------------------------ workbench


@async_test
async def test_the_workbench_sends_from_inside_the_lab(
    session: AsyncSession, admin_user: User, fake_docker: Any
) -> None:
    """The request runs via exec on a lab container, so an isolated lab is
    testable and nothing about the isolation model bends."""
    lab = await _running_lab(session, admin_user)

    result = await WorkbenchService(session, fake_docker).send(
        lab, service_name="web", method="GET", port=80, path="/"
    )

    assert result["request"]["service"] == "web"
    assert any(name == "exec_command" for name, _ in fake_docker.calls)


@async_test
async def test_the_workbench_prefers_an_attacker_box_as_prober(
    session: AsyncSession, admin_user: User, fake_docker: Any
) -> None:
    """A dedicated `player`/`kali` box sends the request, so a wedged target
    does not block a request against itself."""
    lab = await _running_lab(session, admin_user)

    service = WorkbenchService(session, fake_docker)
    prober = service._prober(lab)

    assert prober is not None
    assert prober.name == "player"


@async_test
async def test_the_workbench_refuses_an_unknown_method(
    session: AsyncSession, admin_user: User, fake_docker: Any
) -> None:
    lab = await _running_lab(session, admin_user)

    with pytest.raises(ConflictError) as caught:
        await WorkbenchService(session, fake_docker).send(
            lab, service_name="web", method="TRACE", port=80, path="/"
        )

    assert caught.value.code == "method_not_allowed"


@async_test
async def test_a_crafted_path_and_header_reach_the_shell_quoted(
    session: AsyncSession, admin_user: User, fake_docker: Any
) -> None:
    """A payload is attacker-crafted by nature; it must not break out of the
    shell that runs curl.

    Asserted by construction: every variable appears in the script only as its
    `shlex.quote`d form. A metacharacter inside a `shlex.quote`d token is inert
    by definition, so checking the quoted form is present — and the raw form is
    not — is the actual security property.
    """
    import shlex

    service = WorkbenchService(session, fake_docker)
    path = "/?q='; id; echo x"
    header_value = "$(whoami)"

    script = service._curl_script("GET", "web", 80, path, {"X-Evil": header_value}, "'; rm -rf /")

    url = "http://web:80/?q='; id; echo x"
    assert shlex.quote(url) in script
    assert shlex.quote("X-Evil: $(whoami)") in script
    assert shlex.quote("'; rm -rf /") in script
    # The raw header value never appears outside its quoted token.
    assert header_value not in script.replace(shlex.quote(f"X-Evil: {header_value}"), "")


@async_test
async def test_the_workbench_needs_a_running_prober(
    session: AsyncSession, admin_user: User, fake_docker: Any
) -> None:
    lab = await _running_lab(session, admin_user)
    for service in lab.services:
        service.state = "exited"

    with pytest.raises(ConflictError) as caught:
        await WorkbenchService(session, fake_docker).send(
            lab, service_name="web", method="GET", port=80, path="/"
        )

    assert caught.value.code == "no_prober"


@async_test
async def test_the_response_is_parsed_into_status_headers_and_body(
    session: AsyncSession, admin_user: User, fake_docker: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.docker.adapter import ExecResult

    lab = await _running_lab(session, admin_user)
    raw = "HTTP/1.1 200 OK\r\nServer: nginx\r\n\r\n<html>hi</html>\nCYBERFORGE_STATUS:200"
    monkeypatch.setattr(
        fake_docker,
        "exec_command",
        lambda *a, **k: _resolved(ExecResult(exit_code=0, stdout=raw, stderr="", duration_ms=1)),
    )

    result = await WorkbenchService(session, fake_docker).send(
        lab, service_name="web", method="GET", port=80, path="/"
    )

    assert result["status_code"] == 200
    assert result["headers"]["Server"] == "nginx"
    assert "hi" in result["body"]


# ------------------------------------------------------------- payload library


@async_test
async def test_the_payload_library_seeds_the_common_categories(
    session: AsyncSession,
) -> None:
    added = await seed_payload_library(session)

    assert added > 0
    library = await WorkbenchService(session).library()
    categories = {p.category for p in library}
    assert {"sqli", "xss", "traversal", "command", "ssti"} <= categories


@async_test
async def test_seeding_payloads_is_idempotent(session: AsyncSession) -> None:
    await seed_payload_library(session)
    first = len(await WorkbenchService(session).library())

    await seed_payload_library(session)
    second = len(await WorkbenchService(session).library())

    assert first == second


@async_test
async def test_a_saved_request_belongs_to_its_owner(
    session: AsyncSession, admin_user: User, student_user: User
) -> None:
    """One user must not delete another's saved request."""
    from app.core.errors import NotFoundError

    service = WorkbenchService(session)
    saved = await service.save(
        admin_user,
        {"name": "mine", "service_name": "web", "method": "GET", "port": 80, "path": "/"},
    )

    with pytest.raises(NotFoundError):
        await service.delete_saved(saved.id, actor=student_user)


async def _resolved(value: Any) -> Any:
    return value
