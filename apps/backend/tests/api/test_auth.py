# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Authentication endpoints, over HTTP."""

from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User

pytestmark = [pytest.mark.api, pytest.mark.asyncio]

API_HEADERS = {"X-Client-Type": "api"}


class TestLogin:
    async def test_valid_credentials_return_tokens(
        self, client: AsyncClient, admin_user: User
    ) -> None:
        response = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin", "password": "TestPassw0rd!23"},
            headers=API_HEADERS,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["access_token"]
        assert body["token_type"] == "bearer"
        assert body["expires_in"] > 0
        # API clients get the refresh token in the body; browsers get a cookie.
        assert body["refresh_token"]

    async def test_login_by_email_works(self, client: AsyncClient, admin_user: User) -> None:
        response = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin@test.local", "password": "TestPassw0rd!23"},
            headers=API_HEADERS,
        )
        assert response.status_code == 200

    async def test_wrong_password_returns_401(self, client: AsyncClient, admin_user: User) -> None:
        response = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin", "password": "wrong-password-entirely"},
            headers=API_HEADERS,
        )
        assert response.status_code == 401
        assert response.json()["code"] == "invalid_credentials"

    async def test_unknown_user_is_indistinguishable_from_a_wrong_password(
        self, client: AsyncClient, admin_user: User
    ) -> None:
        """Identical responses prevent using login as an account-enumeration oracle."""
        unknown = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "does-not-exist", "password": "whatever-password"},
            headers=API_HEADERS,
        )
        wrong = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin", "password": "wrong-password-entirely"},
            headers=API_HEADERS,
        )
        assert unknown.status_code == wrong.status_code == 401
        assert unknown.json()["code"] == wrong.json()["code"]
        assert unknown.json()["detail"] == wrong.json()["detail"]

    async def test_inactive_account_cannot_sign_in(
        self, client: AsyncClient, admin_user: User, session: AsyncSession
    ) -> None:
        admin_user.is_active = False
        await session.commit()

        response = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin", "password": "TestPassw0rd!23"},
            headers=API_HEADERS,
        )
        assert response.status_code == 403
        assert response.json()["code"] == "inactive_user"

    async def test_browser_client_receives_cookies_not_a_body_token(
        self, client: AsyncClient, admin_user: User
    ) -> None:
        response = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin", "password": "TestPassw0rd!23"},
            headers={"X-Client-Type": "web"},
        )
        assert response.status_code == 200
        assert response.json()["refresh_token"] is None
        assert "cyberforge_refresh" in response.cookies
        assert "cyberforge_csrf" in response.cookies

    async def test_malformed_body_returns_422(self, client: AsyncClient) -> None:
        response = await client.post("/api/v1/auth/login", json={"identifier": "admin"})
        assert response.status_code == 422
        assert response.json()["code"] == "validation_error"


class TestTokenRotation:
    async def test_refresh_issues_a_new_token_pair(
        self, client: AsyncClient, admin_user: User
    ) -> None:
        login = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin", "password": "TestPassw0rd!23"},
            headers=API_HEADERS,
        )
        refresh_token = login.json()["refresh_token"]

        response = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": refresh_token}, headers=API_HEADERS
        )
        assert response.status_code == 200
        assert response.json()["refresh_token"] != refresh_token

    async def test_reusing_a_refresh_token_revokes_the_whole_family(
        self, client: AsyncClient, admin_user: User
    ) -> None:
        """Theft detection: presenting a consumed token signs out the family (ADR-0005)."""
        login = await client.post(
            "/api/v1/auth/login",
            json={"identifier": "admin", "password": "TestPassw0rd!23"},
            headers=API_HEADERS,
        )
        original = login.json()["refresh_token"]

        rotated = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": original}, headers=API_HEADERS
        )
        replacement = rotated.json()["refresh_token"]

        # Replaying the consumed token is refused...
        replay = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": original}, headers=API_HEADERS
        )
        assert replay.status_code == 401

        # ...and the legitimate replacement is revoked too, so the real user is
        # forced to re-authenticate and the theft becomes visible.
        after = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": replacement}, headers=API_HEADERS
        )
        assert after.status_code == 401

    async def test_unknown_refresh_token_is_rejected(self, client: AsyncClient) -> None:
        response = await client.post(
            "/api/v1/auth/refresh", json={"refresh_token": "not-a-real-token"}, headers=API_HEADERS
        )
        assert response.status_code == 401

    async def test_refresh_without_a_token_is_rejected(self, client: AsyncClient) -> None:
        response = await client.post("/api/v1/auth/refresh", json={}, headers=API_HEADERS)
        assert response.status_code == 401


class TestProtectedRoutes:
    async def test_unauthenticated_request_returns_problem_json(self, client: AsyncClient) -> None:
        response = await client.get("/api/v1/auth/me")
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/problem+json")
        body = response.json()
        assert body["code"] == "unauthenticated"
        assert body["status"] == 401
        assert "instance" in body

    async def test_garbage_bearer_token_is_rejected(self, client: AsyncClient) -> None:
        response = await client.get(
            "/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"}
        )
        assert response.status_code == 401

    async def test_me_returns_identity_and_permissions(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/auth/me")
        assert response.status_code == 200
        body = response.json()
        assert body["username"] == "admin"
        assert body["role"] == "administrator"
        assert "lab:create" in body["permissions"]

    async def test_deleted_user_loses_access_immediately(
        self, auth_client: AsyncClient, admin_user: User, session: AsyncSession
    ) -> None:
        """A still-valid token must not outlive the account it belongs to."""
        assert (await auth_client.get("/api/v1/auth/me")).status_code == 200

        admin_user.is_active = False
        await session.commit()

        assert (await auth_client.get("/api/v1/auth/me")).status_code == 403


class TestRbacDiscovery:
    async def test_permission_matrix_is_published(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/auth/permissions")
        assert response.status_code == 200
        body = response.json()
        assert set(body["roles"]) == {
            "administrator",
            "instructor",
            "researcher",
            "student",
            "guest",
        }
        assert body["all_permissions"]
        assert body["descriptions"]["guest"]

    async def test_role_catalogue(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/auth/roles")
        assert response.status_code == 200
        roles = response.json()
        assert roles[0]["name"] == "administrator"
        assert roles[0]["permission_count"] > roles[-1]["permission_count"]


class TestSessionsAndLogout:
    async def test_sessions_are_listed(self, auth_client: AsyncClient) -> None:
        response = await auth_client.get("/api/v1/auth/sessions")
        assert response.status_code == 200
        assert len(response.json()) >= 1

    async def test_logout_succeeds_and_is_idempotent(self, auth_client: AsyncClient) -> None:
        first = await auth_client.post("/api/v1/auth/logout")
        assert first.status_code == 200

        second = await auth_client.post("/api/v1/auth/logout")
        assert second.status_code == 200


class TestRegistration:
    async def test_registration_creates_an_account(
        self, client: AsyncClient, admin_user: User
    ) -> None:
        response = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "newuser@test.local",
                "username": "newuser",
                "password": "Str0ng-Passphrase!x",
                "full_name": "New User",
            },
        )
        assert response.status_code == 201
        body = response.json()
        assert body["username"] == "newuser"
        # Not the first account, so it must not be an administrator.
        assert body["role"] == "student"

    async def test_duplicate_username_is_rejected(
        self, client: AsyncClient, admin_user: User
    ) -> None:
        response = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "different@test.local",
                "username": "admin",
                "password": "Str0ng-Passphrase!x",
            },
        )
        assert response.status_code == 409
        assert response.json()["code"] == "already_exists"

    async def test_weak_password_is_rejected(self, client: AsyncClient) -> None:
        response = await client.post(
            "/api/v1/auth/register",
            json={"email": "weak@test.local", "username": "weakuser", "password": "password"},
        )
        assert response.status_code == 422


class TestPasswordChange:
    async def test_change_password_requires_the_current_one(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "wrong-password", "new_password": "An0ther-Str0ng!pass"},
        )
        assert response.status_code == 401

    async def test_successful_change_revokes_sessions(self, auth_client: AsyncClient) -> None:
        response = await auth_client.post(
            "/api/v1/auth/change-password",
            json={"current_password": "TestPassw0rd!23", "new_password": "An0ther-Str0ng!pass"},
        )
        assert response.status_code == 200
        assert "session" in (response.json()["detail"] or "").lower()
