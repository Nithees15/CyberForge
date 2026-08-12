# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""The OIDC flow, end to end against a mock identity provider.

The SSO code was previously unit-reachable but never exercised as a flow: the
discovery fetch, token exchange, JWKS verification, claim mapping and JIT
provisioning had no test that ran them in sequence. These do, with a real
signing key and real JWTs, so a signature or claim check that silently stopped
working would be caught.

`respx` intercepts at the transport layer, which means the outbound guard and
its pinned client still run — the tests exercise the production path.
"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx
import pytest
import respx
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import idp_secrets
from app.core.errors import AuthenticationError
from app.models.identity import IdentityProvider
from app.models.user import User
from app.services.sso_service import SSOError, SSOService

pytestmark = pytest.mark.asyncio

ISSUER = "https://idp.example"
CLIENT_ID = "cyberforge-client"
NONCE = "test-nonce-value"


@pytest.fixture
def signing_key() -> RSAKey:
    """A real key, so the tests verify real signatures rather than a stub."""
    return RSAKey.generate_key(2048, parameters={"kid": "test-key-1"})


@pytest.fixture
def jwks(signing_key: RSAKey) -> dict[str, Any]:
    return {"keys": [signing_key.as_dict(private=False)]}


def make_id_token(
    signing_key: RSAKey,
    *,
    issuer: str = ISSUER,
    audience: str = CLIENT_ID,
    nonce: str = NONCE,
    expires_in: int = 300,
    email: str = "alice@example.com",
    extra: dict[str, Any] | None = None,
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": issuer,
        "sub": "idp-subject-alice",
        "aud": audience,
        "exp": now + expires_in,
        "iat": now,
        "nonce": nonce,
        "email": email,
        "email_verified": True,
        "name": "Alice Example",
        **(extra or {}),
    }
    return jwt.encode({"alg": "RS256", "kid": signing_key.kid}, claims, signing_key)


async def make_provider(session: AsyncSession, **overrides: Any) -> IdentityProvider:
    """Build a provider, letting any field be overridden.

    Defaults go into a dict that overrides update, rather than being passed as
    literal keyword arguments — otherwise overriding one is a duplicate-kwarg
    TypeError rather than an override.
    """
    fields: dict[str, Any] = {
        "slug": "mockidp",
        "name": "Mock IdP",
        "enabled": True,
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "client_secret_encrypted": idp_secrets.encrypt("shhh"),
        "scopes": ["openid", "profile", "email"],
        "authorization_endpoint": f"{ISSUER}/authorize",
        "token_endpoint": f"{ISSUER}/token",
        "jwks_uri": f"{ISSUER}/jwks",
        "userinfo_endpoint": f"{ISSUER}/userinfo",
        "default_role": "student",
        "auto_provision": True,
    }
    fields.update(overrides)

    provider = IdentityProvider(**fields)
    session.add(provider)
    await session.flush()
    return provider


def route_idp(
    signing_key: RSAKey,
    jwks: dict[str, Any],
    *,
    id_token: str,
    userinfo: dict[str, Any] | None = None,
) -> None:
    respx.get(f"{ISSUER}/jwks").mock(return_value=httpx.Response(200, json=jwks))
    respx.post(f"{ISSUER}/token").mock(
        return_value=httpx.Response(
            200, json={"id_token": id_token, "access_token": "at-123", "token_type": "Bearer"}
        )
    )
    respx.get(f"{ISSUER}/userinfo").mock(return_value=httpx.Response(200, json=userinfo or {}))


# ------------------------------------------------------------------ discovery


@respx.mock
async def test_discovery_is_fetched_and_cached(session: AsyncSession) -> None:
    provider = await make_provider(session, authorization_endpoint=None, token_endpoint=None)
    route = respx.get(f"{ISSUER}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token",
                "jwks_uri": f"{ISSUER}/jwks",
                "userinfo_endpoint": f"{ISSUER}/userinfo",
            },
        )
    )

    service = SSOService(session)
    document = await service.discover(provider)
    assert document["token_endpoint"] == f"{ISSUER}/token"

    # Second call is served from the cache — a provider outage must not break
    # sign-in immediately.
    await service.discover(provider)
    assert route.call_count == 1


@respx.mock
async def test_discovery_falls_back_to_the_cache_on_failure(session: AsyncSession) -> None:
    provider = await make_provider(session)
    provider.discovery_cache = {"token_endpoint": f"{ISSUER}/cached-token"}
    from app.db.base import utcnow

    provider.discovery_fetched_at = utcnow()
    await session.flush()

    respx.get(f"{ISSUER}/.well-known/openid-configuration").mock(
        side_effect=httpx.ConnectError("provider is down")
    )

    document = await SSOService(session).discover(provider, force=True)
    assert document["token_endpoint"] == f"{ISSUER}/cached-token"


# ---------------------------------------------------------- authorization URL


async def test_begin_builds_a_pkce_authorization_url(session: AsyncSession) -> None:
    provider = await make_provider(session)
    request = await SSOService(session).begin(provider)

    assert request.authorization_url.startswith(f"{ISSUER}/authorize?")
    assert "code_challenge_method=S256" in request.authorization_url
    assert "response_type=code" in request.authorization_url
    # The verifier must never appear in the URL — that is the whole point of PKCE.
    assert request.code_verifier not in request.authorization_url
    assert len(request.state) >= 32
    assert len(request.nonce) >= 32


# ------------------------------------------------------------- the full flow


@respx.mock
async def test_a_new_user_is_provisioned_on_first_sign_in(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    provider = await make_provider(session)
    route_idp(signing_key, jwks, id_token=make_id_token(signing_key))

    result = await SSOService(session).complete(
        provider, code="auth-code", code_verifier="verifier", expected_nonce=NONCE
    )

    assert result.created is True
    assert result.user.email == "alice@example.com"
    assert result.user.role == "student"
    assert result.user.idp_slug == "mockidp"
    assert result.user.idp_subject == "idp-subject-alice"
    assert result.user.is_federated is True


@respx.mock
async def test_a_returning_user_is_matched_not_duplicated(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    provider = await make_provider(session)
    route_idp(signing_key, jwks, id_token=make_id_token(signing_key))

    service = SSOService(session)
    first = await service.complete(provider, code="c1", code_verifier="v", expected_nonce=NONCE)
    second = await service.complete(provider, code="c2", code_verifier="v", expected_nonce=NONCE)

    assert first.created is True
    assert second.created is False
    assert first.user.id == second.user.id


@respx.mock
async def test_groups_from_userinfo_map_to_a_role(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    """Group claims are frequently absent from the ID token and present only on
    userinfo, which is why the service merges the two."""
    provider = await make_provider(
        session, role_mapping={"groups": {"cyberforge-admins": "administrator"}}
    )
    route_idp(
        signing_key,
        jwks,
        id_token=make_id_token(signing_key),
        userinfo={"groups": ["cyberforge-admins"]},
    )

    result = await SSOService(session).complete(
        provider, code="c", code_verifier="v", expected_nonce=NONCE
    )
    assert result.user.role == "administrator"


# ------------------------------------------------------------- verification


@respx.mock
async def test_a_wrong_nonce_is_rejected(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    """Without this check the flow is replayable."""
    provider = await make_provider(session)
    route_idp(signing_key, jwks, id_token=make_id_token(signing_key, nonce="attacker-nonce"))

    with pytest.raises(SSOError, match="nonce"):
        await SSOService(session).complete(
            provider, code="c", code_verifier="v", expected_nonce=NONCE
        )


@respx.mock
async def test_a_wrong_audience_is_rejected(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    """A token minted for a different client must not be accepted here."""
    provider = await make_provider(session)
    route_idp(signing_key, jwks, id_token=make_id_token(signing_key, audience="some-other-app"))

    with pytest.raises(SSOError):
        await SSOService(session).complete(
            provider, code="c", code_verifier="v", expected_nonce=NONCE
        )


@respx.mock
async def test_a_wrong_issuer_is_rejected(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    provider = await make_provider(session)
    route_idp(signing_key, jwks, id_token=make_id_token(signing_key, issuer="https://evil.example"))

    with pytest.raises(SSOError):
        await SSOService(session).complete(
            provider, code="c", code_verifier="v", expected_nonce=NONCE
        )


@respx.mock
async def test_an_expired_token_is_rejected(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    provider = await make_provider(session)
    route_idp(signing_key, jwks, id_token=make_id_token(signing_key, expires_in=-60))

    with pytest.raises(SSOError):
        await SSOService(session).complete(
            provider, code="c", code_verifier="v", expected_nonce=NONCE
        )


@respx.mock
async def test_a_token_signed_by_the_wrong_key_is_rejected(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    """The signature check is what makes everything else meaningful."""
    provider = await make_provider(session)
    attacker_key = RSAKey.generate_key(2048, parameters={"kid": "test-key-1"})
    route_idp(signing_key, jwks, id_token=make_id_token(attacker_key))

    with pytest.raises(SSOError):
        await SSOService(session).complete(
            provider, code="c", code_verifier="v", expected_nonce=NONCE
        )


@respx.mock
async def test_a_failed_token_exchange_surfaces_as_an_sso_error(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    provider = await make_provider(session)
    respx.get(f"{ISSUER}/jwks").mock(return_value=httpx.Response(200, json=jwks))
    respx.post(f"{ISSUER}/token").mock(
        return_value=httpx.Response(400, json={"error": "invalid_grant"})
    )

    with pytest.raises(SSOError, match="Token exchange failed"):
        await SSOService(session).complete(
            provider, code="bad", code_verifier="v", expected_nonce=NONCE
        )


# --------------------------------------------------------------- provisioning


@respx.mock
async def test_a_domain_outside_the_allow_list_is_refused(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    provider = await make_provider(session, allowed_domains=["corp.example"])
    route_idp(signing_key, jwks, id_token=make_id_token(signing_key, email="alice@gmail.com"))

    # AuthenticationError, not SSOError: the protocol exchange succeeded and the
    # identity is genuine — it is simply not permitted here.
    with pytest.raises(AuthenticationError, match=re.escape("gmail.com")):
        await SSOService(session).complete(
            provider, code="c", code_verifier="v", expected_nonce=NONCE
        )


@respx.mock
async def test_auto_provision_off_refuses_an_unknown_account(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    provider = await make_provider(session, auto_provision=False)
    route_idp(signing_key, jwks, id_token=make_id_token(signing_key))

    with pytest.raises(AuthenticationError, match="automatic provisioning"):
        await SSOService(session).complete(
            provider, code="c", code_verifier="v", expected_nonce=NONCE
        )


@respx.mock
async def test_an_existing_local_account_is_linked_by_email(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    """Matching on email is what stops a duplicate account appearing the first
    time an existing user signs in through the provider."""
    provider = await make_provider(session)
    existing = User(
        email="alice@example.com",
        username="alice",
        hashed_password="x",
        role="researcher",
        is_active=True,
    )
    session.add(existing)
    await session.flush()

    route_idp(signing_key, jwks, id_token=make_id_token(signing_key))

    result = await SSOService(session).complete(
        provider, code="c", code_verifier="v", expected_nonce=NONCE
    )

    assert result.created is False
    assert result.user.id == existing.id
    assert result.user.role == "researcher", "an existing account keeps its role"


@respx.mock
async def test_the_ssrf_guard_still_applies_to_a_private_issuer(
    session: AsyncSession, signing_key: RSAKey, jwks: dict[str, Any]
) -> None:
    """The guard sits in front of every SSO fetch, not only registration."""
    from app.core.net_guard import BlockedAddressError

    provider = await make_provider(
        session,
        slug="private-idp",
        token_endpoint="http://127.0.0.1:9000/token",
    )

    with pytest.raises(BlockedAddressError):
        await SSOService(session).complete(
            provider, code="c", code_verifier="v", expected_nonce=NONCE
        )
