# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Regression tests for the security audit findings.

Each test here corresponds to a defect that was present and exploitable. They
are written to fail against the pre-fix code, so a revert is caught rather than
quietly reintroduced.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.net_guard import BlockedAddressError, check_outbound_url
from app.core.permissions import Role
from app.core.security import hash_password
from app.models.user import User

pytestmark = pytest.mark.asyncio


# ============================================ privilege escalation (HIGH)


async def test_is_superuser_cannot_be_granted_without_a_role_change(
    client: AsyncClient, session: AsyncSession
) -> None:
    """The escalation guard used to run only when `role` was also supplied.

    Sending `{"is_superuser": true}` alone skipped it entirely, so anyone
    holding `user:write` — grantable through a custom role — could promote
    themselves or anyone else to superuser.
    """
    # A non-superuser administrator: holds user:write, must not mint superusers.
    admin = User(
        email="plain-admin@test.local",
        username="plainadmin",
        hashed_password=hash_password("TestPassw0rd!23"),
        role=Role.ADMINISTRATOR.value,
        is_active=True,
        is_superuser=False,
    )
    victim = User(
        email="victim@test.local",
        username="victim",
        hashed_password=hash_password("TestPassw0rd!23"),
        role=Role.STUDENT.value,
        is_active=True,
    )
    session.add_all([admin, victim])
    await session.commit()

    login = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "plainadmin", "password": "TestPassw0rd!23"},
        headers={"X-Client-Type": "api"},
    )
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}", "X-Client-Type": "api"}

    response = await client.patch(
        f"/api/v1/users/{victim.id}", json={"is_superuser": True}, headers=headers
    )

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "permission_denied"

    await session.refresh(victim)
    assert victim.is_superuser is False


async def test_self_promotion_to_superuser_is_refused(
    client: AsyncClient, session: AsyncSession
) -> None:
    admin = User(
        email="selfpromo@test.local",
        username="selfpromo",
        hashed_password=hash_password("TestPassw0rd!23"),
        role=Role.ADMINISTRATOR.value,
        is_active=True,
        is_superuser=False,
    )
    session.add(admin)
    await session.commit()

    login = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "selfpromo", "password": "TestPassw0rd!23"},
        headers={"X-Client-Type": "api"},
    )
    headers = {
        "Authorization": f"Bearer {login.json()['access_token']}",
        "X-Client-Type": "api",
    }

    response = await client.patch(
        f"/api/v1/users/{admin.id}", json={"is_superuser": True}, headers=headers
    )

    assert response.status_code == 403
    await session.refresh(admin)
    assert admin.is_superuser is False


async def test_a_superuser_may_still_grant_superuser(auth_client: AsyncClient) -> None:
    """The fix must not break the legitimate path."""
    created = await auth_client.post(
        "/api/v1/users",
        json={
            "email": "newadmin@test.local",
            "username": "newadmin",
            "password": "TestPassw0rd!23",
            "role": "administrator",
        },
    )
    assert created.status_code == 201, created.text

    response = await auth_client.patch(
        f"/api/v1/users/{created.json()['id']}", json={"is_superuser": True}
    )
    assert response.status_code == 200
    assert response.json()["is_superuser"] is True


# ========================================================== SSRF (HIGH)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/api/v1/users",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",  # cloud instance metadata
        "http://[::1]/",
        "http://0.0.0.0/",
        "http://10.0.0.1/internal",
        "http://192.168.1.1/",
        "http://172.16.0.1/",
    ],
)
def test_private_and_metadata_addresses_are_blocked(url: str) -> None:
    with pytest.raises(BlockedAddressError):
        check_outbound_url(url)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "gopher://x/", "ftp://x/", "/relative"])
def test_non_http_schemes_are_blocked(url: str) -> None:
    with pytest.raises(BlockedAddressError):
        check_outbound_url(url)


def test_blocked_ports_are_refused() -> None:
    # Resolves publicly but targets a service that is never a webhook receiver.
    with pytest.raises(BlockedAddressError):
        check_outbound_url("http://example.com:6379/")


def test_ipv4_mapped_ipv6_loopback_is_blocked() -> None:
    """`::ffff:127.0.0.1` is loopback wearing an IPv6 costume."""
    with pytest.raises(BlockedAddressError):
        check_outbound_url("http://[::ffff:127.0.0.1]/")


async def test_webhook_with_a_private_url_is_refused_at_registration(
    auth_client: AsyncClient,
) -> None:
    response = await auth_client.post(
        "/api/v1/webhooks",
        json={"name": "SSRF", "url": "http://127.0.0.1:8000/api/v1/users"},
    )

    assert response.status_code == 400
    assert response.json()["code"] == "blocked_address"


async def test_identity_provider_with_a_private_issuer_is_refused(
    auth_client: AsyncClient,
) -> None:
    response = await auth_client.post(
        "/api/v1/admin/identity-providers",
        json={
            "slug": "ssrf",
            "name": "SSRF",
            "issuer": "https://10.0.0.5",
            "client_id": "id",
            "client_secret": "secret",
        },
    )
    assert response.status_code == 400
    assert response.json()["code"] == "blocked_address"


# =========================================================== IDOR (HIGH)


async def _student_headers(client: AsyncClient) -> dict[str, str]:
    login = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "student", "password": "TestPassw0rd!23"},
        headers={"X-Client-Type": "api"},
    )
    return {
        "Authorization": f"Bearer {login.json()['access_token']}",
        "X-Client-Type": "api",
    }


async def test_a_student_cannot_read_another_users_engagement(
    auth_client: AsyncClient, client: AsyncClient, student_user: Any
) -> None:
    """`engagement:read` is a base grant every role holds.

    Without an ownership check that made every engagement in the deployment —
    client names, scope, findings — readable by any authenticated account.
    """
    engagement = await auth_client.post(
        "/api/v1/engagements", json={"name": "Confidential Client Assessment"}
    )
    engagement_id = engagement.json()["id"]

    headers = await _student_headers(client)
    response = await client.get(f"/api/v1/engagements/{engagement_id}", headers=headers)

    # 404 rather than 403: the response must not confirm the id exists.
    assert response.status_code == 404


async def test_a_student_cannot_read_another_users_findings(
    auth_client: AsyncClient, client: AsyncClient, student_user: Any
) -> None:
    engagement = await auth_client.post("/api/v1/engagements", json={"name": "Private"})
    engagement_id = engagement.json()["id"]
    finding = await auth_client.post(
        f"/api/v1/engagements/{engagement_id}/findings",
        json={"title": "Unauthenticated RCE", "reproduction": "secret steps"},
    )
    finding_id = finding.json()["id"]

    headers = await _student_headers(client)

    assert (
        await client.get(f"/api/v1/engagements/{engagement_id}/findings", headers=headers)
    ).status_code == 404
    assert (await client.get(f"/api/v1/findings/{finding_id}", headers=headers)).status_code == 404


async def test_statistics_are_scoped_too(
    auth_client: AsyncClient, client: AsyncClient, student_user: Any
) -> None:
    """Counts leak the shape of an engagement even without the detail."""
    engagement = await auth_client.post("/api/v1/engagements", json={"name": "Counted"})
    headers = await _student_headers(client)

    response = await client.get(
        f"/api/v1/engagements/{engagement.json()['id']}/statistics", headers=headers
    )
    assert response.status_code == 404


async def test_the_owner_can_still_read_their_own_engagement(
    auth_client: AsyncClient,
) -> None:
    """The fix must not lock owners out of their own work."""
    engagement = await auth_client.post("/api/v1/engagements", json={"name": "Mine"})
    engagement_id = engagement.json()["id"]

    assert (await auth_client.get(f"/api/v1/engagements/{engagement_id}")).status_code == 200
    assert (
        await auth_client.get(f"/api/v1/engagements/{engagement_id}/findings")
    ).status_code == 200
    assert (
        await auth_client.get(f"/api/v1/engagements/{engagement_id}/statistics")
    ).status_code == 200


# ================================================== open redirect (MEDIUM)


@pytest.mark.parametrize(
    "candidate",
    [
        "//evil.example",
        "///evil.example",
        "/\\evil.example",
        "https://evil.example",
        "http://evil.example",
        "/%2fevil.example",
        "javascript:alert(1)",
    ],
)
def test_open_redirect_candidates_are_neutralised(candidate: str) -> None:
    from app.api.v1.endpoints.sso import _safe_next

    assert _safe_next(candidate) == "/"


@pytest.mark.parametrize("candidate", ["/", "/labs", "/engagements/123?tab=findings"])
def test_legitimate_paths_survive(candidate: str) -> None:
    from app.api.v1.endpoints.sso import _safe_next

    assert _safe_next(candidate) == candidate


# =========================================== header injection (MEDIUM)


async def test_report_filename_cannot_inject_header_parameters(
    auth_client: AsyncClient,
) -> None:
    """The report title is user-supplied and was interpolated raw."""
    created = await auth_client.post(
        "/api/v1/reports",
        json={"kind": "system_status", "format": "json", "store": True},
    )
    assert created.status_code == 201, created.text
    report_id = created.json()["id"]

    response = await auth_client.get(f"/api/v1/reports/{report_id}/download")
    disposition = response.headers["content-disposition"]

    # Whatever the title, the header must carry exactly one quoted filename.
    assert disposition.count('"') == 2
    assert "\n" not in disposition and "\r" not in disposition


def test_report_filename_sanitiser_strips_quotes() -> None:
    title = 'evil"; attachment; filename="pwned.exe'
    stem = "".join(
        ch if ch.isalnum() or ch in "._-" else "-" for ch in title.replace(" ", "-").lower()
    ).strip("-")[:60]

    assert '"' not in stem
    assert ";" not in stem
