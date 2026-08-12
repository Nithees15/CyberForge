# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Editing a service from the browser.

The UI's edit form sends every field it manages, including `healthcheck: null`
when no healthcheck is configured. That used to 500: the update loop's guards
read `... and value is not None`, which skipped the conversion but then fell
through to a plain `setattr` that assigned None anyway.

The NOT NULL constraint does not catch it. These are JSON columns, so None is
stored as the JSON value `null` — a legitimate value for the column — and comes
back as None, where the response model (which declares a dict) rejects it. The
result was that saving any service from the browser failed, and the service
became unreadable through the API afterwards.
"""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.lab import Lab, LabService
from app.models.user import User

pytestmark = pytest.mark.asyncio


async def _lab_with_service(session: AsyncSession, owner: User) -> tuple[str, str]:
    lab = Lab(
        slug="edit-me",
        name="Edit me",
        status="stopped",
        owner_id=owner.id,
        memory_limit_mb=256,
    )
    session.add(lab)
    await session.flush()
    service = LabService(
        lab_id=lab.id,
        name="challenge",
        image="busybox:1.37",
        networks=["ctfnet"],
        ports=[{"container": 8080, "host": 18080}],
        memory_limit_mb=128,
        position=0,
    )
    session.add(service)
    await session.commit()
    return str(lab.id), str(service.id)


async def test_saving_a_service_with_a_null_healthcheck_succeeds(
    session: AsyncSession, admin_user: User, auth_client: AsyncClient
) -> None:
    """Exactly what the browser sends when no healthcheck is configured."""
    lab_id, service_id = await _lab_with_service(session, admin_user)

    response = await auth_client.patch(
        f"/api/v1/labs/{lab_id}/services/{service_id}",
        json={"image": "hello-flag:1", "healthcheck": None},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["image"] == "hello-flag:1"
    assert body["healthcheck"] == {}, "an explicit null must clear to empty, not to None"


@pytest.mark.parametrize(
    ("field", "empty"),
    [
        ("healthcheck", {}),
        ("capabilities", {}),
        ("environment", {}),
        ("ports", []),
        ("volumes", []),
        ("networks", []),
    ],
)
async def test_every_container_column_clears_to_empty(
    session: AsyncSession,
    admin_user: User,
    auth_client: AsyncClient,
    field: str,
    empty: object,
) -> None:
    """None of these columns may ever hold a JSON null."""
    lab_id, service_id = await _lab_with_service(session, admin_user)

    response = await auth_client.patch(
        f"/api/v1/labs/{lab_id}/services/{service_id}", json={field: None}
    )

    assert response.status_code == 200, response.text
    assert response.json()[field] == empty

    stored = (
        await session.execute(sa.select(LabService).where(LabService.id == uuid.UUID(service_id)))
    ).scalar_one()
    await session.refresh(stored)
    assert getattr(stored, field) == empty, "a JSON null reached the database"


async def test_a_normal_edit_still_works(
    session: AsyncSession, admin_user: User, auth_client: AsyncClient
) -> None:
    """The fix must not flatten values that were actually supplied."""
    lab_id, service_id = await _lab_with_service(session, admin_user)

    response = await auth_client.patch(
        f"/api/v1/labs/{lab_id}/services/{service_id}",
        json={
            "image": "hello-flag:1",
            "ports": [{"container": 8080, "host": 19090, "protocol": "tcp"}],
            "environment": {"CTF_FLAG": "CYBERFORGE{test}"},
            "capabilities": {"add": ["CHOWN"], "drop": ["ALL"], "privileged": False},
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ports"][0]["host"] == 19090
    assert body["environment"] == {"CTF_FLAG": "CYBERFORGE{test}"}
    assert body["capabilities"]["add"] == ["CHOWN"]


@pytest.mark.parametrize(("field", "empty"), [("config", {}), ("networks_spec", [])])
async def test_the_lab_has_the_same_container_columns(
    session: AsyncSession,
    admin_user: User,
    auth_client: AsyncClient,
    field: str,
    empty: object,
) -> None:
    """`config` and `networks_spec` are NOT NULL JSON columns on the lab itself,
    and were reachable by the identical route."""
    lab_id, _ = await _lab_with_service(session, admin_user)

    response = await auth_client.patch(f"/api/v1/labs/{lab_id}", json={field: None})

    assert response.status_code == 200, response.text
    assert response.json()[field] == empty


async def test_a_service_row_holding_a_json_null_is_still_readable(
    session: AsyncSession, admin_user: User, auth_client: AsyncClient
) -> None:
    """Rows written before the fix must not be permanently unreadable.

    Without the response-side coercion, such a row 500s on every read — so the
    service could neither be inspected nor repaired through the API.
    """
    lab_id, service_id = await _lab_with_service(session, admin_user)

    await session.execute(
        sa.update(LabService).where(LabService.id == uuid.UUID(service_id)).values(healthcheck=None)
    )
    await session.commit()

    response = await auth_client.get(f"/api/v1/labs/{lab_id}")

    assert response.status_code == 200, response.text
    service = response.json()["services"][0]
    assert service["healthcheck"] == {}
