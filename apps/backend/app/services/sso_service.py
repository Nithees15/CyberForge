# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""OIDC single sign-on with JIT provisioning and claim-based role mapping.

Implements the authorization-code flow with PKCE. PKCE is used even though this
is a confidential client, because it costs nothing and closes code-interception
regardless of client type.

Security properties that matter:

* **State is bound to the session** and single-use, so a forged callback cannot
  complete a login the user did not start.
* **ID tokens are verified against the provider's JWKS** — signature, issuer,
  audience and expiry. An unverified ID token is just an attacker-supplied JSON
  blob.
* **Nonce is checked** against the value sent in the authorization request,
  which is what stops a token replayed from another session.
* **Domain allow-listing** — a provider that federates the whole internet must
  not implicitly grant access to it.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any

import httpx
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.crypto import idp_secrets
from app.core.errors import AppError, AuthenticationError, NotFoundError
from app.core.logging import get_logger
from app.core.net_guard import BlockedAddressError, check_outbound_url, guarded_client
from app.core.permissions import Role
from app.core.security import generate_opaque_token, hash_password
from app.db.base import utcnow
from app.models.identity import IdentityProvider
from app.models.user import User
from app.services.audit_service import AuditService, RequestContext

logger = get_logger(__name__)

#: How long an authorization request may stay outstanding.
STATE_TTL_SECONDS = 600
DISCOVERY_CACHE_SECONDS = 3600


class SSOError(AppError):
    status_code = 400
    code = "sso_error"
    title = "Single sign-on failed"


@dataclass(slots=True)
class AuthorizationRequest:
    """What the browser needs to start a login, plus what to remember."""

    authorization_url: str
    state: str
    nonce: str
    code_verifier: str


@dataclass(slots=True)
class SSOResult:
    user: User
    created: bool
    provider: str


class SSOService:
    """OIDC provider management and the authorization-code flow."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.audit = AuditService(session)

    # -------------------------------------------------------------- providers
    async def get_provider(self, slug: str) -> IdentityProvider:
        result = await self.session.execute(
            sa.select(IdentityProvider).where(
                IdentityProvider.slug == slug, IdentityProvider.deleted_at.is_(None)
            )
        )
        provider = result.unique().scalar_one_or_none()
        if provider is None:
            raise NotFoundError("Identity provider", slug)
        return provider

    async def list_enabled(self) -> list[IdentityProvider]:
        """Providers offered on the login screen."""
        result = await self.session.execute(
            sa.select(IdentityProvider)
            .where(IdentityProvider.enabled.is_(True), IdentityProvider.deleted_at.is_(None))
            .order_by(IdentityProvider.name)
        )
        return list(result.unique().scalars().all())

    async def discover(self, provider: IdentityProvider, *, force: bool = False) -> dict[str, Any]:
        """Fetch and cache the provider's OIDC discovery document.

        Cached so a provider outage does not immediately break sign-in, and so
        every login does not incur an extra round-trip.
        """
        fresh = (
            provider.discovery_cache
            and provider.discovery_fetched_at is not None
            and (utcnow() - provider.discovery_fetched_at).total_seconds() < DISCOVERY_CACHE_SECONDS
        )
        if fresh and not force:
            return dict(provider.discovery_cache)

        url = f"{provider.issuer.rstrip('/')}/.well-known/openid-configuration"
        try:
            target = check_outbound_url(url, settings=self.settings)
            async with guarded_client(target, timeout=10) as client:
                response = await client.get(url)
                response.raise_for_status()
                document: dict[str, Any] = response.json()
        except Exception as exc:
            if provider.discovery_cache:
                logger.warning(
                    "oidc_discovery_failed_using_cache", provider=provider.slug, error=str(exc)
                )
                return dict(provider.discovery_cache)
            raise SSOError(f"Could not fetch OIDC discovery document from {url}: {exc}") from exc

        provider.discovery_cache = document
        provider.discovery_fetched_at = utcnow()
        await self.session.flush()
        return document

    async def _endpoints(self, provider: IdentityProvider) -> dict[str, str]:
        """Resolve endpoints, preferring explicit configuration over discovery."""
        document: dict[str, Any] = {}
        if not (provider.authorization_endpoint and provider.token_endpoint):
            document = await self.discover(provider)

        return {
            "authorization": provider.authorization_endpoint
            or str(document.get("authorization_endpoint", "")),
            "token": provider.token_endpoint or str(document.get("token_endpoint", "")),
            "userinfo": provider.userinfo_endpoint or str(document.get("userinfo_endpoint", "")),
            "jwks": provider.jwks_uri or str(document.get("jwks_uri", "")),
        }

    def redirect_uri(self, provider: IdentityProvider) -> str:
        base = self.settings.sso_redirect_base_url.rstrip("/")
        return f"{base}{self.settings.api_v1_prefix}/auth/sso/{provider.slug}/callback"

    # ------------------------------------------------------------------ flow
    async def begin(self, provider: IdentityProvider) -> AuthorizationRequest:
        """Build the authorization URL and the values to verify on callback."""
        endpoints = await self._endpoints(provider)
        if not endpoints["authorization"]:
            raise SSOError(f"Provider '{provider.slug}' has no authorization endpoint")

        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        code_verifier = secrets.token_urlsafe(64)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )

        params = {
            "response_type": "code",
            "client_id": provider.client_id,
            "redirect_uri": self.redirect_uri(provider),
            "scope": " ".join(provider.scopes or ["openid", "profile", "email"]),
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        query = "&".join(f"{k}={httpx.QueryParams({k: v})[k]}" for k, v in params.items())
        separator = "&" if "?" in endpoints["authorization"] else "?"

        return AuthorizationRequest(
            authorization_url=f"{endpoints['authorization']}{separator}{query}",
            state=state,
            nonce=nonce,
            code_verifier=code_verifier,
        )

    async def complete(
        self,
        provider: IdentityProvider,
        *,
        code: str,
        code_verifier: str,
        expected_nonce: str,
        request: RequestContext | None = None,
    ) -> SSOResult:
        """Exchange the code, verify the ID token, and resolve the user."""
        endpoints = await self._endpoints(provider)
        client_secret = idp_secrets.decrypt(provider.client_secret_encrypted)

        try:
            target = check_outbound_url(endpoints["token"], settings=self.settings)
            async with guarded_client(target, timeout=15) as client:
                response = await client.post(
                    endpoints["token"],
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "redirect_uri": self.redirect_uri(provider),
                        "client_id": provider.client_id,
                        "client_secret": client_secret,
                        "code_verifier": code_verifier,
                    },
                    headers={"Accept": "application/json"},
                )
                response.raise_for_status()
                tokens: dict[str, Any] = response.json()
        except BlockedAddressError:
            raise
        except Exception as exc:
            raise SSOError(f"Token exchange failed: {exc}") from exc

        id_token = tokens.get("id_token")
        if not id_token:
            raise SSOError("The provider did not return an id_token")

        claims = await self._verify_id_token(provider, id_token, endpoints["jwks"], expected_nonce)

        # userinfo often carries claims (groups especially) the ID token omits.
        if endpoints["userinfo"] and tokens.get("access_token"):
            claims = {
                **claims,
                **await self._fetch_userinfo(endpoints["userinfo"], tokens["access_token"]),
            }

        return await self._resolve_user(provider, claims, request=request)

    async def _verify_id_token(
        self, provider: IdentityProvider, id_token: str, jwks_uri: str, expected_nonce: str
    ) -> dict[str, Any]:
        """Verify signature, issuer, audience, expiry and nonce."""
        from joserfc import jwt as jose_jwt  # noqa: PLC0415
        from joserfc.jwk import KeySet  # noqa: PLC0415

        if not jwks_uri:
            raise SSOError("Provider has no JWKS URI; the id_token cannot be verified")

        try:
            target = check_outbound_url(jwks_uri, settings=self.settings)
            async with guarded_client(target, timeout=10) as client:
                jwks_response = await client.get(jwks_uri)
                jwks_response.raise_for_status()
                key_set = KeySet.import_key_set(jwks_response.json())
            token = jose_jwt.decode(id_token, key_set)
            claims: dict[str, Any] = dict(token.claims)
        except BlockedAddressError:
            raise
        except Exception as exc:
            raise SSOError(f"id_token verification failed: {exc}") from exc

        if claims.get("iss", "").rstrip("/") != provider.issuer.rstrip("/"):
            raise SSOError("id_token issuer does not match the configured provider")

        audience = claims.get("aud")
        audiences = audience if isinstance(audience, list) else [audience]
        if provider.client_id not in audiences:
            raise SSOError("id_token audience does not match the configured client id")

        if int(claims.get("exp", 0)) < int(time.time()):
            raise SSOError("id_token has expired")

        # Without this check, a token captured from another session could be
        # replayed into this one.
        if claims.get("nonce") != expected_nonce:
            raise SSOError("id_token nonce does not match the authorization request")

        return claims

    async def _fetch_userinfo(self, endpoint: str, access_token: str) -> dict[str, Any]:
        try:
            target = check_outbound_url(endpoint, settings=self.settings)
            async with guarded_client(target, timeout=10) as client:
                response = await client.get(
                    endpoint, headers={"Authorization": f"Bearer {access_token}"}
                )
                response.raise_for_status()
                return dict(response.json())
        except Exception as exc:  # noqa: BLE001 — userinfo is supplementary
            logger.warning("oidc_userinfo_failed", error=str(exc))
            return {}

    # --------------------------------------------------------- provisioning
    def map_role(self, provider: IdentityProvider, claims: dict[str, Any]) -> str:
        """Map IdP claims to a CyberForge role.

        ``role_mapping`` is ``{claim_name: {claim_value: role}}``. First match
        wins, evaluated in declaration order so an administrator mapping placed
        first takes precedence over a broader one.
        """
        for claim_name, mapping in (provider.role_mapping or {}).items():
            value = claims.get(claim_name)
            if value is None or not isinstance(mapping, dict):
                continue
            values = value if isinstance(value, list) else [value]
            for candidate in values:
                mapped = mapping.get(str(candidate))
                if mapped and mapped in {role.value for role in Role}:
                    return str(mapped)
        return provider.default_role

    async def _resolve_user(
        self,
        provider: IdentityProvider,
        claims: dict[str, Any],
        *,
        request: RequestContext | None = None,
    ) -> SSOResult:
        subject = str(claims.get("sub", "")).strip()
        email = str(claims.get("email", "")).strip().lower()
        if not subject:
            raise SSOError("The provider returned no subject claim")
        if not email:
            raise SSOError("The provider returned no email claim; CyberForge requires one")

        if provider.allowed_domains:
            domain = email.rpartition("@")[2]
            if domain not in {d.lower().lstrip("@") for d in provider.allowed_domains}:
                await self.audit.record_denied(
                    "auth.sso_domain_rejected",
                    actor=None,
                    reason=f"Email domain '{domain}' is not allowed for provider '{provider.slug}'",
                    request=request,
                )
                await self.session.commit()
                raise AuthenticationError(
                    f"Accounts on the '{domain}' domain may not sign in through this provider."
                )

        # Match on (provider, subject) first — the subject is stable, the email
        # is not. Falling back to email links a pre-created local account.
        result = await self.session.execute(
            sa.select(User).where(User.idp_slug == provider.slug, User.idp_subject == subject)
        )
        user = result.unique().scalar_one_or_none()
        created = False

        if user is None:
            result = await self.session.execute(
                sa.select(User).where(sa.func.lower(User.email) == email)
            )
            user = result.unique().scalar_one_or_none()

        role = self.map_role(provider, claims)

        if user is None:
            if not provider.auto_provision:
                raise AuthenticationError(
                    "No CyberForge account exists for this identity, and automatic "
                    "provisioning is disabled for this provider."
                )
            user = User(
                email=email,
                username=self._derive_username(claims, email),
                full_name=str(claims.get("name") or "").strip() or None,
                # Federated accounts have no usable local password. A random
                # one is stored so the column is never empty and no code path
                # can accidentally treat it as "no password set".
                hashed_password=hash_password(generate_opaque_token(32)),
                role=role,
                is_active=True,
                is_verified=bool(claims.get("email_verified", True)),
                idp_slug=provider.slug,
                idp_subject=subject,
                password_changed_at=utcnow(),
            )
            self.session.add(user)
            created = True
        else:
            user.idp_slug = provider.slug
            user.idp_subject = subject
            if user.full_name is None and claims.get("name"):
                user.full_name = str(claims["name"])
            # Re-apply role mapping on every login, so a change in the IdP takes
            # effect without manual intervention. Superusers are exempt so a
            # mapping mistake cannot demote the last administrator.
            if provider.role_mapping and not user.is_superuser:
                user.role = role

        user.record_successful_login()
        provider.last_login_at = utcnow()
        provider.login_count += 1
        await self.session.flush()

        await self.audit.record(
            "auth.sso_login",
            actor=user,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message=(
                f"Signed in via '{provider.slug}'" + (" (account provisioned)" if created else "")
            ),
            context={"provider": provider.slug, "role": user.role, "created": created},
            request=request,
        )
        return SSOResult(user=user, created=created, provider=provider.slug)

    @staticmethod
    def _derive_username(claims: dict[str, Any], email: str) -> str:
        candidate = str(
            claims.get("preferred_username") or claims.get("nickname") or email.split("@")[0]
        ).lower()
        cleaned = "".join(ch for ch in candidate if ch.isalnum() or ch in "._-")
        return (cleaned or "user")[:64].ljust(3, "0")
