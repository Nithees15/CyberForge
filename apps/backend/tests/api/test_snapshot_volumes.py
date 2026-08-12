# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Opt-in volume capture on snapshots.

A snapshot that claims to hold your data and does not is worse than one that
never offered. So the properties pinned here are mostly about honesty:

* capture happens only when both gates are open — the server setting and the
  per-snapshot flag;
* a snapshot's manifest states what it actually captured, never more;
* a restore stages the data and the *next start* writes it, because a restore
  runs against a stopped lab where no container exists to write into;
* a staged restore is consumed once, so a later start does not silently revert
  work done since.
"""

from __future__ import annotations

import tarfile
import uuid
from io import BytesIO
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ConflictError
from app.models.enums import LabStatus, SnapshotKind
from app.models.lab import Lab, LabService
from app.models.user import User
from app.schemas.lab import SnapshotCreate, SnapshotRestoreRequest
from app.services.snapshot_service import SnapshotService

asyncio = pytest.mark.asyncio


@pytest.fixture
def volume_capture_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Open the server-side gate for the duration of one test."""
    settings = get_settings()
    monkeypatch.setattr(settings, "snapshot_volume_capture_enabled", True, raising=False)


async def _running_lab(
    session: AsyncSession,
    owner: User,
    *,
    volumes: list[dict[str, Any]] | None = None,
    status: str = LabStatus.RUNNING.value,
) -> Lab:
    lab = Lab(
        slug=f"vol-{uuid.uuid4().hex[:8]}",
        name="Volume lab",
        status=status,
        owner_id=owner.id,
        memory_limit_mb=256,
        config={},
    )
    session.add(lab)
    await session.flush()
    session.add(
        LabService(
            lab_id=lab.id,
            name="db",
            image="alpine:3.20",
            state="running",
            container_id="c-db",
            volumes=volumes
            if volumes is not None
            else [{"source": "dbdata", "target": "/var/lib/data", "type": "volume", "mode": "rw"}],
            networks=["labnet"],
            position=0,
        )
    )
    await session.commit()

    from app.repositories.lab import LabRepository

    loaded = await LabRepository(session).get_full(lab.id)
    assert loaded is not None
    return loaded


def _service(session: AsyncSession, docker: Any, storage: Any) -> SnapshotService:
    return SnapshotService(session, docker=docker, storage=storage)


# ------------------------------------------------------------------ the gates


@asyncio
async def test_volume_capture_is_off_by_default(
    session: AsyncSession, admin_user: User, fake_docker: Any, temp_storage: Any
) -> None:
    """Asking for data on a server that has not enabled it is refused, not ignored."""
    lab = await _running_lab(session, admin_user)

    with pytest.raises(ConflictError) as caught:
        await _service(session, fake_docker, None).create(
            lab,
            SnapshotCreate(name="with-data", include_volume_data=True),
            actor=admin_user,
        )

    assert caught.value.code == "volume_capture_disabled"


@asyncio
async def test_a_default_snapshot_captures_no_data_even_when_enabled(
    session: AsyncSession, admin_user: User, fake_docker: Any, volume_capture_on: None
) -> None:
    """Enabling the setting must not change what an ordinary snapshot does."""
    lab = await _running_lab(session, admin_user)

    snapshot = await _service(session, fake_docker, None).create(
        lab, SnapshotCreate(name="definition-only"), actor=admin_user
    )

    assert snapshot.manifest["captures_volume_data"] is False
    assert "volume_archives" not in snapshot.manifest
    assert not any(call[0] == "get_archive" for call in fake_docker.calls)


@asyncio
async def test_a_stopped_lab_cannot_have_its_volumes_captured(
    session: AsyncSession, admin_user: User, fake_docker: Any, volume_capture_on: None
) -> None:
    """Docker reads a path through a container; a stopped lab has none.

    Refused rather than downgraded to a definition-only snapshot, which is the
    silent-wrong-answer the whole feature has to avoid.
    """
    lab = await _running_lab(session, admin_user, status=LabStatus.STOPPED.value)

    with pytest.raises(ConflictError) as caught:
        await _service(session, fake_docker, None).create(
            lab, SnapshotCreate(name="cold", include_volume_data=True), actor=admin_user
        )

    assert "running" in str(caught.value).lower()


# ---------------------------------------------------------------- the capture


@asyncio
async def test_capture_records_every_volume_with_a_checksum(
    session: AsyncSession, admin_user: User, fake_docker: Any, volume_capture_on: None
) -> None:
    lab = await _running_lab(session, admin_user)

    snapshot = await _service(session, fake_docker, None).create(
        lab, SnapshotCreate(name="with-data", include_volume_data=True), actor=admin_user
    )

    assert snapshot.manifest["captures_volume_data"] is True
    archives = snapshot.manifest["volume_archives"]
    assert len(archives) == 1
    assert archives[0]["service"] == "db"
    assert archives[0]["target"] == "/var/lib/data"
    assert len(archives[0]["sha256"]) == 64
    assert archives[0]["size_bytes"] > 0


@asyncio
async def test_the_archive_is_a_real_tar(
    session: AsyncSession, admin_user: User, fake_docker: Any, volume_capture_on: None
) -> None:
    """Stored bytes must be openable, or a restore fails only at restore time."""
    lab = await _running_lab(session, admin_user)
    service = _service(session, fake_docker, None)

    snapshot = await service.create(
        lab, SnapshotCreate(name="tarred", include_volume_data=True), actor=admin_user
    )

    key = snapshot.manifest["volume_archives"][0]["storage_key"]
    stored = await service.storage.repo.get_by_key(key)
    assert stored is not None
    with tarfile.open(fileobj=BytesIO(await service.storage.read(stored))) as archive:
        assert archive.getnames()


@asyncio
async def test_bind_and_tmpfs_mounts_are_skipped(
    session: AsyncSession, admin_user: User, fake_docker: Any, volume_capture_on: None
) -> None:
    """A bind lives on the host and is not the lab's to copy; tmpfs is not meant
    to survive. Skipping them is the point, so it is asserted rather than assumed."""
    lab = await _running_lab(
        session,
        admin_user,
        volumes=[
            {"source": "/srv/host", "target": "/mnt/host", "type": "bind", "mode": "ro"},
            {"source": "scratch", "target": "/tmp/scratch", "type": "tmpfs", "mode": "rw"},
            {"source": "keep", "target": "/data", "type": "volume", "mode": "rw"},
        ],
    )

    snapshot = await _service(session, fake_docker, None).create(
        lab, SnapshotCreate(name="mixed", include_volume_data=True), actor=admin_user
    )

    assert [a["target"] for a in snapshot.manifest["volume_archives"]] == ["/data"]


@asyncio
async def test_an_oversized_volume_is_refused_rather_than_truncated(
    session: AsyncSession,
    admin_user: User,
    fake_docker: Any,
    volume_capture_on: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A short tar restores as silent data loss, so the limit refuses."""
    monkeypatch.setattr(get_settings(), "snapshot_max_volume_bytes", 16, raising=False)
    lab = await _running_lab(session, admin_user)

    with pytest.raises(Exception, match="limit"):
        await _service(session, fake_docker, None).create(
            lab, SnapshotCreate(name="too-big", include_volume_data=True), actor=admin_user
        )


# ---------------------------------------------------------------- the restore


@asyncio
async def test_restore_stages_the_archives_for_the_next_start(
    session: AsyncSession, admin_user: User, fake_docker: Any, volume_capture_on: None
) -> None:
    lab = await _running_lab(session, admin_user)
    service = _service(session, fake_docker, None)
    snapshot = await service.create(
        lab, SnapshotCreate(name="restorable", include_volume_data=True), actor=admin_user
    )
    await session.commit()

    lab.status = LabStatus.STOPPED.value
    await session.commit()

    restored = await service.restore(
        snapshot,
        SnapshotRestoreRequest(create_safety_snapshot=False, restore_volume_data=True),
        actor=admin_user,
    )

    pending = restored.config["pending_volume_restore"]
    assert len(pending) == 1
    assert pending[0]["target"] == "/var/lib/data"
    assert pending[0]["storage_key"]


@asyncio
async def test_not_asking_for_the_data_clears_any_stale_staging(
    session: AsyncSession, admin_user: User, fake_docker: Any, volume_capture_on: None
) -> None:
    """A definition-only restore must not inherit a previous one's staging."""
    lab = await _running_lab(session, admin_user)
    service = _service(session, fake_docker, None)
    snapshot = await service.create(
        lab, SnapshotCreate(name="staged", include_volume_data=True), actor=admin_user
    )
    await session.commit()
    lab.status = LabStatus.STOPPED.value
    lab.config = {"pending_volume_restore": [{"service": "db", "target": "/old"}]}
    await session.commit()

    restored = await service.restore(
        snapshot,
        SnapshotRestoreRequest(create_safety_snapshot=False, restore_volume_data=False),
        actor=admin_user,
    )

    assert restored.config["pending_volume_restore"] == []


@asyncio
async def test_hard_delete_removes_the_archives_too(
    session: AsyncSession, admin_user: User, fake_docker: Any, volume_capture_on: None
) -> None:
    """Deleting only the manifest would orphan the largest objects we write."""
    lab = await _running_lab(session, admin_user)
    service = _service(session, fake_docker, None)
    snapshot = await service.create(
        lab, SnapshotCreate(name="doomed", include_volume_data=True), actor=admin_user
    )
    key = snapshot.manifest["volume_archives"][0]["storage_key"]
    await session.commit()

    await service.delete(snapshot, actor=admin_user, hard=True)
    await session.commit()

    assert await service.storage.repo.get_by_key(key) is None


# --------------------------------------------------------------- the response


@asyncio
async def test_the_summary_says_whether_a_snapshot_holds_data(
    session: AsyncSession, admin_user: User, fake_docker: Any, volume_capture_on: None
) -> None:
    """Visible in a *list*, not only in the detail: restoring is irreversible
    enough that it should not require opening each one to find out."""
    from app.services.lab_service import snapshot_summary

    lab = await _running_lab(session, admin_user)
    service = _service(session, fake_docker, None)

    plain = await service.create(lab, SnapshotCreate(name="plain"), actor=admin_user)
    rich = await service.create(
        lab, SnapshotCreate(name="rich", include_volume_data=True), actor=admin_user
    )

    assert snapshot_summary(plain)["captures_volume_data"] is False
    assert snapshot_summary(plain)["volume_archive_count"] == 0
    assert snapshot_summary(rich)["captures_volume_data"] is True
    assert snapshot_summary(rich)["volume_archive_count"] == 1


@asyncio
async def test_the_api_still_defaults_to_a_definition_only_snapshot(
    session: AsyncSession, admin_user: User, sample_lab: Lab, auth_client: Any
) -> None:
    """The endpoint's default must not change with the feature landing."""
    response = await auth_client.post(
        f"/api/v1/labs/{sample_lab.id}/snapshots",
        json={"name": f"api-{uuid.uuid4().hex[:6]}", "kind": SnapshotKind.MANUAL.value},
    )

    assert response.status_code in (200, 201), response.text
    assert response.json()["captures_volume_data"] is False
