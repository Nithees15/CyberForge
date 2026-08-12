# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Published ports on isolated networks.

Docker accepts ``-p 8080:80`` on a container attached only to an ``internal``
network and then never routes it. The container starts, the lab reports
``running``, and the port silently does nothing — verified against a real
Docker engine before this guard was written (ADR-0033).

Failing loudly at start time is the whole point, so these tests pin both the
refusal and the escape hatch.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError
from app.models.lab import Lab, LabService
from app.models.user import User
from app.services.lab_lifecycle import LabLifecycleService

pytestmark = pytest.mark.asyncio


async def _lab_with(
    session: AsyncSession,
    owner: User,
    *,
    ports: list[dict[str, int]] | None = None,
    networks_spec: list[dict[str, object]] | None = None,
    service_networks: list[str] | None = None,
) -> Lab:
    lab = Lab(
        slug="port-trap",
        name="Port Trap",
        status="stopped",
        owner_id=owner.id,
        memory_limit_mb=256,
        networks_spec=networks_spec or [],
    )
    session.add(lab)
    await session.flush()
    session.add(
        LabService(
            lab_id=lab.id,
            name="web",
            image="nginx:1.27-alpine",
            networks=service_networks or ["labnet"],
            ports=ports or [],
            memory_limit_mb=128,
            position=0,
        )
    )
    await session.commit()

    from app.repositories.lab import LabRepository

    loaded = await LabRepository(session).get_full(lab.id)
    assert loaded is not None
    return loaded


async def test_published_port_on_an_isolated_network_is_refused(
    session: AsyncSession, admin_user: User, fake_docker
) -> None:
    lab = await _lab_with(session, admin_user, ports=[{"host": 8080, "container": 80}])
    service = LabLifecycleService(session)

    with pytest.raises(ConflictError) as exc:
        await service._ensure_networks(lab)

    assert exc.value.code == "isolated_network_publishes_port"
    assert "internal" in exc.value.detail, "the message must explain why, not just refuse"


async def test_declaring_the_network_routed_allows_the_port(
    session: AsyncSession, admin_user: User, fake_docker
) -> None:
    lab = await _lab_with(
        session,
        admin_user,
        ports=[{"host": 8080, "container": 80}],
        networks_spec=[{"name": "labnet", "internal": False}],
    )

    mapping = await LabLifecycleService(session)._ensure_networks(lab)

    assert "labnet" in mapping
    created = next(n for n in fake_docker.networks.values() if n.name.endswith("labnet"))
    assert created.internal is False


async def test_isolated_network_without_published_ports_is_fine(
    session: AsyncSession, admin_user: User, fake_docker
) -> None:
    """The common case: an isolated lab with no host exposure at all."""
    lab = await _lab_with(session, admin_user, ports=[])

    mapping = await LabLifecycleService(session)._ensure_networks(lab)

    created = next(n for n in fake_docker.networks.values() if n.name.endswith("labnet"))
    assert created.internal is True
    assert "labnet" in mapping


async def test_container_only_ports_do_not_trip_the_guard(
    session: AsyncSession, admin_user: User, fake_docker
) -> None:
    """A port with no host mapping is container-to-container, which works fine
    on an internal network."""
    lab = await _lab_with(session, admin_user, ports=[{"container": 80}])

    await LabLifecycleService(session)._ensure_networks(lab)

    created = next(n for n in fake_docker.networks.values() if n.name.endswith("labnet"))
    assert created.internal is True


async def test_the_guard_is_per_network(
    session: AsyncSession, admin_user: User, fake_docker
) -> None:
    """A routed network for the exposed service and an isolated one for the
    rest is the normal shape of a realistic lab — it must be allowed."""
    lab = await _lab_with(
        session,
        admin_user,
        ports=[{"host": 8080, "container": 80}],
        service_networks=["dmz"],
        networks_spec=[{"name": "dmz", "internal": False}, {"name": "internal", "internal": True}],
    )

    mapping = await LabLifecycleService(session)._ensure_networks(lab)

    assert set(mapping) == {"dmz"}, "only networks a service references are created"


async def test_networks_default_to_isolated(
    session: AsyncSession, admin_user: User, fake_docker
) -> None:
    """Isolated is the right default posture for a security lab: a mistake
    should leave a lab unreachable, not expose it."""
    lab = await _lab_with(session, admin_user)
    service = LabLifecycleService(session)

    assert service._declared_network(lab, "anything") == {"name": "anything", "internal": True}


# ------------------------------------------------- changing the declaration


async def test_an_existing_network_is_recreated_when_the_declaration_changes(
    session: AsyncSession, admin_user: User, fake_docker
) -> None:
    """The route by which the port trap was actually defeated.

    A lab started isolated, so the Docker network was created ``internal``. The
    author then declared it routed and published a port. The guard checks the
    *declaration*, saw ``internal: false`` and allowed the start — but the real
    network still existed and was reused unchanged, so Docker silently dropped
    the port. The lab reported ``running`` and answered nothing: exactly the
    outcome the guard exists to prevent, reached by editing a lab rather than
    creating one.
    """
    lab = await _lab_with(session, admin_user, ports=[])
    service = LabLifecycleService(session)

    await service._ensure_networks(lab)
    first = next(n for n in fake_docker.networks.values() if n.name.endswith("labnet"))
    assert first.internal is True

    # The author publishes a port and declares the network routed.
    lab.services[0].ports = [{"host": 8080, "container": 80}]
    lab.networks_spec = [{"name": "labnet", "internal": False}]
    await session.flush()

    await service._ensure_networks(lab)

    current = [n for n in fake_docker.networks.values() if n.name.endswith("labnet")]
    assert len(current) == 1, "the stale network must not be left alongside the new one"
    assert current[0].internal is False, (
        "the network still contradicts the declaration — the published port would be dropped"
    )


async def test_an_unchanged_declaration_reuses_the_network(
    session: AsyncSession, admin_user: User, fake_docker
) -> None:
    """Recreating on every start would drop container connectivity for no reason."""
    lab = await _lab_with(session, admin_user, ports=[])
    service = LabLifecycleService(session)

    await service._ensure_networks(lab)
    original = next(n for n in fake_docker.networks.values() if n.name.endswith("labnet"))

    await service._ensure_networks(lab)
    current = next(n for n in fake_docker.networks.values() if n.name.endswith("labnet"))

    assert current.id == original.id
