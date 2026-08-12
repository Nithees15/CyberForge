# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""MFA, teams, quotas, custom roles, webhooks, jobs and audit-integrity endpoints."""

from __future__ import annotations

from typing import Any

import pyotp
import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


# ----------------------------------------------------------------------- MFA


async def test_mfa_status_starts_empty(auth_client: AsyncClient) -> None:
    body = (await auth_client.get("/api/v1/auth/mfa")).json()

    assert body == {
        "enabled": False,
        "enrolment_pending": False,
        "required": False,
        "label": None,
        "last_used_at": None,
        "recovery_codes_remaining": 0,
    }


async def test_full_enrolment_flow(auth_client: AsyncClient) -> None:
    enrol = await auth_client.post("/api/v1/auth/mfa/enrol", json={"label": "Phone"})
    assert enrol.status_code == 201, enrol.text
    challenge = enrol.json()

    assert challenge["provisioning_uri"].startswith("otpauth://totp/")
    assert len(challenge["recovery_codes"]) == 10

    confirm = await auth_client.post(
        "/api/v1/auth/mfa/confirm",
        json={"code": pyotp.TOTP(challenge["secret"]).now()},
    )
    assert confirm.status_code == 200
    assert confirm.json()["enabled"] is True
    assert confirm.json()["required"] is True


async def test_confirming_with_a_bad_code_fails(auth_client: AsyncClient) -> None:
    await auth_client.post("/api/v1/auth/mfa/enrol", json={})
    response = await auth_client.post("/api/v1/auth/mfa/confirm", json={"code": "000000"})

    assert response.status_code == 400
    assert response.json()["code"] == "mfa_invalid_code"


async def test_login_requires_the_second_factor_once_enrolled(
    auth_client: AsyncClient,
) -> None:
    enrol = (await auth_client.post("/api/v1/auth/mfa/enrol", json={})).json()
    await auth_client.post(
        "/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(enrol["secret"]).now()}
    )

    without_code = await auth_client.post(
        "/api/v1/auth/login",
        json={"identifier": "admin", "password": "TestPassw0rd!23"},
        headers={"X-Client-Type": "api", "Authorization": ""},
    )
    assert without_code.status_code == 401
    assert without_code.json()["code"] == "mfa_required"


async def test_login_rejects_a_wrong_second_factor(auth_client: AsyncClient) -> None:
    enrol = (await auth_client.post("/api/v1/auth/mfa/enrol", json={})).json()
    await auth_client.post(
        "/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(enrol["secret"]).now()}
    )

    response = await auth_client.post(
        "/api/v1/auth/login",
        json={"identifier": "admin", "password": "TestPassw0rd!23", "mfa_code": "000000"},
        headers={"X-Client-Type": "api"},
    )

    assert response.status_code == 401
    assert response.json()["code"] == "mfa_invalid"


async def test_login_still_reports_a_wrong_password_as_invalid_credentials(
    auth_client: AsyncClient,
) -> None:
    """The MFA gate must not change how a wrong password is reported, or it
    becomes an oracle for which accounts have MFA enabled."""
    enrol = (await auth_client.post("/api/v1/auth/mfa/enrol", json={})).json()
    await auth_client.post(
        "/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(enrol["secret"]).now()}
    )

    response = await auth_client.post(
        "/api/v1/auth/login",
        json={"identifier": "admin", "password": "WrongPassword!99"},
        headers={"X-Client-Type": "api"},
    )

    assert response.json()["code"] == "invalid_credentials"


async def test_recovery_codes_need_a_valid_code_to_regenerate(
    auth_client: AsyncClient,
) -> None:
    enrol = (await auth_client.post("/api/v1/auth/mfa/enrol", json={})).json()
    await auth_client.post(
        "/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(enrol["secret"]).now()}
    )

    refused = await auth_client.post("/api/v1/auth/mfa/recovery-codes", json={"code": "000000"})
    assert refused.status_code == 401

    accepted = await auth_client.post(
        "/api/v1/auth/mfa/recovery-codes", json={"code": enrol["recovery_codes"][0]}
    )
    assert accepted.status_code == 200
    assert len(accepted.json()) == 10


# --------------------------------------------------------------------- teams


async def test_team_lifecycle(auth_client: AsyncClient, student_user: Any) -> None:
    created = await auth_client.post("/api/v1/teams", json={"name": "Red Team", "max_labs": 5})
    assert created.status_code == 201, created.text
    team = created.json()
    assert team["slug"] == "red-team"

    added = await auth_client.post(
        f"/api/v1/teams/{team['id']}/members", json={"user_id": str(student_user.id)}
    )
    assert added.status_code == 201
    assert added.json()["team_role"] == "member"

    members = await auth_client.get(f"/api/v1/teams/{team['id']}/members")
    assert [m["username"] for m in members.json()] == ["student"]

    duplicate = await auth_client.post(
        f"/api/v1/teams/{team['id']}/members", json={"user_id": str(student_user.id)}
    )
    assert duplicate.status_code == 409

    removed = await auth_client.delete(f"/api/v1/teams/{team['id']}/members/{student_user.id}")
    assert removed.status_code == 200

    deleted = await auth_client.delete(f"/api/v1/teams/{team['id']}")
    assert deleted.status_code == 200
    assert (await auth_client.get(f"/api/v1/teams/{team['id']}")).status_code == 404


async def test_duplicate_team_slug_is_a_conflict(auth_client: AsyncClient) -> None:
    await auth_client.post("/api/v1/teams", json={"name": "Red Team"})
    response = await auth_client.post("/api/v1/teams", json={"name": "red team"})
    assert response.status_code == 409


# -------------------------------------------------------------------- quotas


async def test_own_quota_reports_source_and_usage(auth_client: AsyncClient) -> None:
    body = (await auth_client.get("/api/v1/quotas/me")).json()

    assert body["source"]["max_labs"] == "global"
    assert body["used_labs"] == 0


async def test_setting_an_override_changes_the_source(
    auth_client: AsyncClient, student_user: Any
) -> None:
    response = await auth_client.put(
        f"/api/v1/quotas/users/{student_user.id}", json={"max_labs": 3}
    )

    assert response.status_code == 200
    assert response.json()["max_labs"] == 3
    assert response.json()["source"]["max_labs"] == "user"


async def test_clearing_an_override_re_inherits(
    auth_client: AsyncClient, student_user: Any
) -> None:
    await auth_client.put(f"/api/v1/quotas/users/{student_user.id}", json={"max_labs": 3})
    response = await auth_client.put(
        f"/api/v1/quotas/users/{student_user.id}", json={"max_labs": None}
    )

    assert response.json()["source"]["max_labs"] == "global"


# --------------------------------------------------------------- custom roles


async def test_custom_role_lifecycle(auth_client: AsyncClient, student_user: Any) -> None:
    created = await auth_client.post(
        "/api/v1/roles/custom",
        json={"name": "Lab Builder", "permissions": ["lab:create", "lab:delete"]},
    )
    assert created.status_code == 201, created.text
    role = created.json()
    assert role["slug"] == "lab-builder"

    granted = await auth_client.post(
        f"/api/v1/users/{student_user.id}/roles", json={"role_id": role["id"]}
    )
    assert granted.status_code == 200

    effective = await auth_client.get(f"/api/v1/users/{student_user.id}/effective-permissions")
    assert "lab:create" in effective.json()

    revoked = await auth_client.delete(f"/api/v1/users/{student_user.id}/roles/{role['id']}")
    assert revoked.status_code == 200

    after = await auth_client.get(f"/api/v1/users/{student_user.id}/effective-permissions")
    assert "lab:create" not in after.json()


async def test_unknown_permission_is_rejected_at_creation(auth_client: AsyncClient) -> None:
    """Resolution tolerates unknown names; accepting a typo here would create a
    role that silently grants nothing."""
    response = await auth_client.post(
        "/api/v1/roles/custom",
        json={"name": "Typo", "permissions": ["lab:crate"]},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "unknown_permission"


async def test_a_grant_cannot_expire_in_the_past(
    auth_client: AsyncClient, student_user: Any
) -> None:
    role = (
        await auth_client.post("/api/v1/roles/custom", json={"name": "Temp", "permissions": []})
    ).json()

    response = await auth_client.post(
        f"/api/v1/users/{student_user.id}/roles",
        json={"role_id": role["id"], "expires_at": "2020-01-01T00:00:00Z"},
    )

    assert response.status_code == 409


# ------------------------------------------------------------------ webhooks


async def test_webhook_secret_is_returned_once(auth_client: AsyncClient) -> None:
    created = await auth_client.post(
        "/api/v1/webhooks",
        json={"name": "SIEM", "url": "https://siem.example/hook", "events": ["lab.started"]},
    )
    assert created.status_code == 201, created.text
    assert created.json()["secret"]

    listed = (await auth_client.get("/api/v1/webhooks")).json()
    assert len(listed) == 1
    assert "secret" not in listed[0], "the secret must never appear again"


async def test_webhook_url_must_be_http(auth_client: AsyncClient) -> None:
    response = await auth_client.post(
        "/api/v1/webhooks", json={"name": "Bad", "url": "ftp://example.com/hook"}
    )
    assert response.status_code == 422


async def test_webhook_events_are_discoverable(auth_client: AsyncClient) -> None:
    events = (await auth_client.get("/api/v1/webhooks/events")).json()

    assert "lab.started" in events
    assert all("." in event for event in events)


async def test_re_enabling_clears_the_failure_state(auth_client: AsyncClient) -> None:
    created = (
        await auth_client.post(
            "/api/v1/webhooks", json={"name": "Flaky", "url": "https://example.com/hook"}
        )
    ).json()

    await auth_client.patch(f"/api/v1/webhooks/{created['id']}", json={"enabled": False})
    response = await auth_client.patch(f"/api/v1/webhooks/{created['id']}", json={"enabled": True})

    assert response.json()["consecutive_failures"] == 0
    assert response.json()["disabled_reason"] is None


async def test_deleted_webhook_disappears(auth_client: AsyncClient) -> None:
    created = (
        await auth_client.post(
            "/api/v1/webhooks", json={"name": "Gone", "url": "https://example.com/hook"}
        )
    ).json()

    assert (await auth_client.delete(f"/api/v1/webhooks/{created['id']}")).status_code == 200
    assert (await auth_client.get("/api/v1/webhooks")).json() == []


# ---------------------------------------------------------------------- jobs


async def test_queue_stats_lists_registered_handlers(auth_client: AsyncClient) -> None:
    # Importing the handlers module is what registers them.
    import app.services.job_handlers  # noqa: F401

    body = (await auth_client.get("/api/v1/jobs/stats")).json()

    assert body["pending"] == 0
    assert "lab.auto_sleep" in body["registered_kinds"]
    assert body["worker_running"] is False


async def test_job_list_is_paginated(auth_client: AsyncClient) -> None:
    body = (await auth_client.get("/api/v1/jobs")).json()

    assert body["items"] == []
    assert body["meta"]["total"] == 0


async def test_unknown_job_is_not_found(auth_client: AsyncClient) -> None:
    response = await auth_client.get("/api/v1/jobs/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404


# ----------------------------------------------------------------- integrity


async def test_audit_chain_verifies_after_real_activity(auth_client: AsyncClient) -> None:
    """The login that produced this client already wrote audit entries."""
    body = (await auth_client.get("/api/v1/audit/verify")).json()

    assert body["valid"] is True
    assert body["checked"] >= 1
    assert body["head_hash"]


async def test_session_policy_is_reported(auth_client: AsyncClient) -> None:
    body = (await auth_client.get("/api/v1/security/session-policy")).json()

    assert body["mfa_required_globally"] is False
    assert body["sso_enabled"] is False


# --------------------------------------------------------------------- SSO


async def test_sso_provider_list_is_public_and_empty(client: AsyncClient) -> None:
    response = await client.get("/api/v1/auth/sso/providers")

    assert response.status_code == 200, "the login screen must reach this unauthenticated"
    assert response.json() == []


async def test_identity_provider_secret_is_never_returned(auth_client: AsyncClient) -> None:
    created = await auth_client.post(
        "/api/v1/admin/identity-providers",
        json={
            "slug": "okta",
            "name": "Okta",
            "issuer": "https://example.okta.com",
            "client_id": "0oa1234",
            "client_secret": "super-secret-value",
        },
    )

    assert created.status_code == 201, created.text
    assert "client_secret" not in created.json()
    assert "super-secret-value" not in created.text


async def test_plaintext_issuer_is_rejected(auth_client: AsyncClient) -> None:
    response = await auth_client.post(
        "/api/v1/admin/identity-providers",
        json={
            "slug": "insecure",
            "name": "Insecure",
            "issuer": "http://idp.example.com",
            "client_id": "id",
            "client_secret": "secret",
        },
    )
    assert response.status_code == 422


async def test_localhost_issuer_is_blocked_by_the_ssrf_guard(
    auth_client: AsyncClient,
) -> None:
    """The schema permits an http://localhost issuer for development, but the
    outbound guard still refuses it — the server would otherwise fetch a
    loopback URL an administrator chose, which is the SSRF primitive.

    A development deployment that genuinely needs this sets
    CYBERFORGE_ALLOW_PRIVATE_OUTBOUND_REQUESTS=true.
    """
    response = await auth_client.post(
        "/api/v1/admin/identity-providers",
        json={
            "slug": "local-dev",
            "name": "Local Keycloak",
            "issuer": "http://localhost:8080/realms/test",
            "client_id": "id",
            "client_secret": "secret",
        },
    )
    assert response.status_code == 400
    assert response.json()["code"] == "blocked_address"


async def test_localhost_issuer_is_permitted_with_the_escape_hatch(
    auth_client: AsyncClient, settings
) -> None:
    original = settings.allow_private_outbound_requests
    settings.allow_private_outbound_requests = True
    try:
        response = await auth_client.post(
            "/api/v1/admin/identity-providers",
            json={
                "slug": "local-dev-2",
                "name": "Local Keycloak",
                "issuer": "http://localhost:8080/realms/test",
                "client_id": "id",
                "client_secret": "secret",
            },
        )
        assert response.status_code == 201, response.text
    finally:
        settings.allow_private_outbound_requests = original


# ------------------------------------------------------------- authorisation


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/v1/webhooks"),
        ("get", "/api/v1/jobs/stats"),
        ("get", "/api/v1/audit/verify"),
        ("get", "/api/v1/admin/identity-providers"),
        ("get", "/api/v1/roles/custom"),
    ],
)
async def test_privileged_endpoints_reject_a_student(
    client: AsyncClient, student_user: Any, method: str, path: str
) -> None:
    login = await client.post(
        "/api/v1/auth/login",
        json={"identifier": "student", "password": "TestPassw0rd!23"},
        headers={"X-Client-Type": "api"},
    )
    headers = {
        "Authorization": f"Bearer {login.json()['access_token']}",
        "X-Client-Type": "api",
    }

    response = await getattr(client, method)(path, headers=headers)
    assert response.status_code == 403
