# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Unpacking a staged volume restore during `start`.

A snapshot restore runs against a *stopped* lab, so it cannot write volume data
at the time it is asked for — Docker only writes into a path through a
container, and there is none yet. The archives are staged on the lab and the
next start unpacks them between `create_container` and `start_container`.

Three things must hold, and each has been a real bug class elsewhere in this
codebase:

* the unpack happens **before** the process starts, not after;
* a failure to restore fails the *service*, rather than starting a lab that
  claims to hold data it does not;
* the staging is consumed exactly once, or every later start silently reverts
  whatever the learner did since.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.lab import Lab, LabService
from app.models.user import User
from app.services.lab_lifecycle import LabLifecycleService
from app.services.storage.service import StorageService

pytestmark = pytest.mark.asyncio


async def _staged_lab(
    session: AsyncSession,
    owner: User,
    *,
    storage_key: str,
    target: str = "/var/lib/data",
    service_name: str = "db",
) -> Lab:
    lab = Lab(
        slug="restore-me",
        name="Restore me",
        status="stopped",
        owner_id=owner.id,
        memory_limit_mb=256,
        networks_spec=[{"name": "labnet", "internal": True}],
        config={
            "pending_volume_restore": [
                {
                    "service": service_name,
                    "target": target,
                    "storage_key": storage_key,
                    "sha256": "x" * 64,
                }
            ]
        },
    )
    session.add(lab)
    await session.flush()
    session.add(
        LabService(
            lab_id=lab.id,
            name="db",
            image="alpine:3.20",
            networks=["labnet"],
            volumes=[{"source": "dbdata", "target": target, "type": "volume", "mode": "rw"}],
            memory_limit_mb=128,
            position=0,
        )
    )
    await session.commit()

    from app.repositories.lab import LabRepository

    loaded = await LabRepository(session).get_full(lab.id)
    assert loaded is not None
    return loaded


async def _store(session: AsyncSession, owner: User, payload: bytes = b"tar-bytes") -> str:
    stored = await StorageService(session).store_bytes(
        payload, filename="dbdata.tar", owner=owner, audit=False
    )
    await session.commit()
    return stored.object_key


async def test_the_archive_is_unpacked_before_the_container_starts(
    session: AsyncSession, admin_user: User, fake_docker: Any, temp_storage: Any
) -> None:
    """Unpacking after start would write files under a live process."""
    key = await _store(session, admin_user)
    lab = await _staged_lab(session, admin_user, storage_key=key)

    await LabLifecycleService(session).start(lab, actor=admin_user)

    verbs = [name for name, _ in fake_docker.calls]
    assert "put_archive" in verbs
    assert verbs.index("put_archive") < verbs.index("start_container")


async def test_the_archive_lands_in_the_mount_parent(
    session: AsyncSession, admin_user: User, fake_docker: Any, temp_storage: Any
) -> None:
    """A Docker archive of `/var/lib/data` contains a `data/` member, so
    unpacking it *at* `/var/lib/data` would produce `/var/lib/data/data`."""
    key = await _store(session, admin_user)
    lab = await _staged_lab(session, admin_user, storage_key=key)

    await LabLifecycleService(session).start(lab, actor=admin_user)

    paths = [args[1] for name, args in fake_docker.calls if name == "put_archive"]
    assert paths == ["/var/lib"]


async def test_the_staging_is_consumed_by_a_successful_start(
    session: AsyncSession, admin_user: User, fake_docker: Any, temp_storage: Any
) -> None:
    """Otherwise every later start reverts work done since the restore."""
    key = await _store(session, admin_user)
    lab = await _staged_lab(session, admin_user, storage_key=key)

    await LabLifecycleService(session).start(lab, actor=admin_user)

    assert lab.config["pending_volume_restore"] == []


async def test_a_second_start_does_not_write_the_archive_again(
    session: AsyncSession, admin_user: User, fake_docker: Any, temp_storage: Any
) -> None:
    key = await _store(session, admin_user)
    lab = await _staged_lab(session, admin_user, storage_key=key)
    lifecycle = LabLifecycleService(session)

    await lifecycle.start(lab, actor=admin_user)
    await lifecycle.stop(lab, actor=admin_user)
    fake_docker.calls.clear()
    await lifecycle.start(lab, actor=admin_user)

    assert not any(name == "put_archive" for name, _ in fake_docker.calls)


async def test_a_missing_archive_fails_the_service_rather_than_starting_it(
    session: AsyncSession, admin_user: User, fake_docker: Any, temp_storage: Any
) -> None:
    """Starting anyway would hand back a lab the user believes holds their data."""
    lab = await _staged_lab(session, admin_user, storage_key="snapshot/gone.tar")

    result = await LabLifecycleService(session).start(lab, actor=admin_user)

    assert "db" in result.failed
    assert "missing from storage" in result.failed["db"]
    assert not result.succeeded


async def test_a_lab_with_no_staging_is_untouched(
    session: AsyncSession, admin_user: User, fake_docker: Any, sample_lab: Lab
) -> None:
    """The overwhelmingly common path must not gain a storage read."""
    from app.repositories.lab import LabRepository

    lab = await LabRepository(session).get_full(sample_lab.id)
    assert lab is not None

    await LabLifecycleService(session).start(lab, actor=admin_user)

    assert not any(name == "put_archive" for name, _ in fake_docker.calls)
