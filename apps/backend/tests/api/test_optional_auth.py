# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Optional authentication must not silently downgrade a bad token.

`GET /labs` serves both anonymous visitors (who see PUBLIC labs) and signed-in
users (who see their own). The dependency that resolves "the user, if any"
originally swallowed every authentication failure and returned `None`.

That turned an expired token into an *empty list* rather than an error. Found
live: `cyberforge lab ls` printed `No labs.` against a database holding five,
because the CLI's access token had aged out during the session. Nothing failed,
so the CLI's refresh-on-expiry never fired, and the user was told something
untrue about their own data.

The rule these pin: **absent credentials are anonymous; present-but-rejected
credentials are an error.**
"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.lab import Lab
from app.models.user import User

pytestmark = pytest.mark.asyncio

LABS = "/api/v1/labs"


async def _private_lab(session: AsyncSession, owner: User) -> Lab:
    lab = Lab(
        slug=f"private-{uuid.uuid4().hex[:8]}",
        name="Private lab",
        status="stopped",
        visibility="private",
        owner_id=owner.id,
        memory_limit_mb=256,
    )
    session.add(lab)
    await session.commit()
    return lab


async def test_no_credentials_still_gets_the_public_view(
    session: AsyncSession, admin_user: User, client: AsyncClient
) -> None:
    """The reason optional auth exists at all — must keep working."""
    await _private_lab(session, admin_user)

    response = await client.get(LABS)

    assert response.status_code == 200
    assert response.json()["items"] == []


async def test_an_expired_token_is_rejected_rather_than_ignored(
    session: AsyncSession, admin_user: User, client: AsyncClient
) -> None:
    """The live failure, as a test.

    Before the fix this returned `200 []` — indistinguishable from "you own no
    labs", which is the wrong answer rather than merely an unhelpful one.
    """
    await _private_lab(session, admin_user)
    token, _ = create_access_token(admin_user.id, expires_in=-60)

    response = await client.get(LABS, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert response.json()["code"] in {"token_expired", "authentication_failed"}


async def test_a_garbage_token_is_rejected_rather_than_ignored(
    session: AsyncSession, admin_user: User, client: AsyncClient
) -> None:
    await _private_lab(session, admin_user)

    response = await client.get(LABS, headers={"Authorization": "Bearer not-a-jwt"})

    assert response.status_code == 401


async def test_a_token_for_a_deleted_account_is_rejected(
    session: AsyncSession, client: AsyncClient
) -> None:
    """A token that outlives its account must not read as an anonymous visitor."""
    token, _ = create_access_token(uuid.uuid4())

    response = await client.get(LABS, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


async def test_a_valid_token_still_sees_its_own_labs(
    session: AsyncSession, admin_user: User, auth_client: AsyncClient
) -> None:
    """The fix must not cost the working path."""
    lab = await _private_lab(session, admin_user)

    response = await auth_client.get(f"{LABS}?size=100")

    assert response.status_code == 200
    assert lab.slug in {item["slug"] for item in response.json()["items"]}
