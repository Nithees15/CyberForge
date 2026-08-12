# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Single sign-on: the OIDC authorization-code flow, and provider administration.

The flow is authorization-code **with PKCE**, and the transient values (state,
nonce, code verifier) are held server-side in the cache rather than in a cookie.
A cookie would work, but the cache keeps the verifier out of the browser
entirely, which is the point of PKCE in the first place.
"""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import RedirectResponse

from app.api.deps import (
    AuthRateLimit,
    AuthServiceDep,
    CacheDep,
    DbSession,
    RequestCtx,
    SettingsDep,
    SSOServiceDep,
    require,
)
from app.api.v1.endpoints.auth import set_session_cookies
from app.core.crypto import idp_secrets
from app.core.errors import AlreadyExistsError, NotFoundError
from app.core.net_guard import check_outbound_url
from app.core.permissions import Permission
from app.db.base import utcnow
from app.models.identity import IdentityProvider
from app.schemas.common import MessageResponse
from app.schemas.enterprise import (
    IdentityProviderCreate,
    IdentityProviderResponse,
    IdentityProviderUpdate,
    SSOProviderSummary,
)
from app.services.sso_service import STATE_TTL_SECONDS, SSOError

router = APIRouter(tags=["Single sign-on"])

_STATE_PREFIX = "sso:state:"


def _safe_next(path: str) -> str:
    r"""Constrain the post-login destination to a path on this origin.

    `startswith("/")` is not sufficient: a browser reads `//evil.com` as a
    protocol-relative absolute URL, and `/\evil.com` is normalised the same way
    by several browsers. Both would turn the callback into an open redirect,
    which is exactly the primitive a phishing flow needs after a real login.
    """
    candidate = (path or "/").strip()
    if not candidate.startswith("/"):
        return "/"
    # Reject anything a browser could read as a host: a second slash or a
    # backslash in the authority position.
    if candidate.startswith("//") or candidate.startswith("/\\"):
        return "/"
    if "://" in candidate or candidate.startswith("/%2f") or candidate.startswith("/%5c"):
        return "/"
    return candidate


def _provider_dict(provider: IdentityProvider) -> dict[str, Any]:
    return {
        "id": str(provider.id),
        "slug": provider.slug,
        "name": provider.name,
        "kind": provider.kind,
        "enabled": provider.enabled,
        "issuer": provider.issuer,
        "client_id": provider.client_id,
        "scopes": list(provider.scopes or []),
        "role_mapping": dict(provider.role_mapping or {}),
        "default_role": provider.default_role,
        "auto_provision": provider.auto_provision,
        "allowed_domains": list(provider.allowed_domains or []),
        "last_login_at": provider.last_login_at,
        "login_count": provider.login_count,
        "created_at": provider.created_at,
    }


# ------------------------------------------------------------------- login flow


@router.get(
    "/auth/sso/providers",
    response_model=list[SSOProviderSummary],
    summary="Enabled sign-in providers",
    description=(
        "Unauthenticated. Returns only the slug, display name and kind of each enabled "
        "provider — enough to render sign-in buttons, and nothing an attacker can use."
    ),
)
async def list_providers(sso: SSOServiceDep) -> list[SSOProviderSummary]:
    return [
        SSOProviderSummary(slug=p.slug, name=p.name, kind=p.kind) for p in await sso.list_enabled()
    ]


@router.get(
    "/auth/sso/{slug}/start",
    summary="Begin single sign-on",
    description=(
        "Redirects the browser to the provider's authorization endpoint.\n\n"
        "Pass `redirect=false` to receive the URL as JSON instead — useful for a SPA that "
        "wants to control the navigation itself."
    ),
    dependencies=[AuthRateLimit],
    response_class=Response,
)
async def start_sso(
    slug: str,
    sso: SSOServiceDep,
    cache: CacheDep,
    redirect: bool = Query(True, description="Issue a 307 redirect instead of returning JSON."),
    next_path: str = Query(
        "/", alias="next", max_length=200, description="Where to land after a successful sign-in."
    ),
) -> Response:
    provider = await sso.get_provider(slug)
    if not provider.enabled:
        raise SSOError(f"Provider '{slug}' is not enabled")

    authorization = await sso.begin(provider)
    await cache.set(
        f"{_STATE_PREFIX}{authorization.state}",
        json.dumps(
            {
                "slug": provider.slug,
                "nonce": authorization.nonce,
                "code_verifier": authorization.code_verifier,
                "next": _safe_next(next_path),
            }
        ),
        ttl=STATE_TTL_SECONDS,
    )

    if redirect:
        return RedirectResponse(authorization.authorization_url, status_code=307)
    return Response(
        content=json.dumps({"authorization_url": authorization.authorization_url}),
        media_type="application/json",
    )


@router.get(
    "/auth/sso/{slug}/callback",
    summary="Single sign-on callback",
    description=(
        "The provider redirects here with an authorization code. On success the session "
        "cookies are set and the browser is redirected to the original destination.\n\n"
        "The state parameter is consumed on first use, so a replayed callback fails."
    ),
    dependencies=[AuthRateLimit],
    response_class=Response,
)
async def sso_callback(
    slug: str,
    sso: SSOServiceDep,
    auth: AuthServiceDep,
    cache: CacheDep,
    settings: SettingsDep,
    request_ctx: RequestCtx,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> Response:
    if error:
        raise SSOError(f"The provider rejected the sign-in: {error_description or error}")
    if not code or not state:
        raise SSOError("The provider callback was missing 'code' or 'state'")

    key = f"{_STATE_PREFIX}{state}"
    stored = await cache.get(key)
    if stored is None:
        raise SSOError(
            "This sign-in request has expired or was already used. Start again from the login page."
        )
    await cache.delete(key)  # single use

    context = json.loads(stored)
    if context["slug"] != slug:
        raise SSOError("The callback does not match the provider the sign-in started with")

    provider = await sso.get_provider(slug)
    result = await sso.complete(
        provider,
        code=code,
        code_verifier=context["code_verifier"],
        expected_nonce=context["nonce"],
        request=request_ctx,
    )

    tokens = await auth.issue_for_verified_user(
        result.user, method=f"sso:{provider.slug}", request=request_ctx
    )
    response = RedirectResponse(context.get("next", "/"), status_code=303)
    set_session_cookies(response, tokens, settings)
    return response


# ---------------------------------------------------------------- administration


@router.get(
    "/admin/identity-providers",
    response_model=list[IdentityProviderResponse],
    summary="List identity providers",
)
async def list_identity_providers(
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.IDP_MANAGE))],
) -> list[IdentityProviderResponse]:
    result = await session.execute(
        sa.select(IdentityProvider)
        .where(IdentityProvider.deleted_at.is_(None))
        .order_by(IdentityProvider.name)
    )
    return [
        IdentityProviderResponse.model_validate(_provider_dict(p))
        for p in result.unique().scalars().all()
    ]


@router.post(
    "/admin/identity-providers",
    response_model=IdentityProviderResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add an identity provider",
    description=(
        "The client secret is encrypted at rest with a key derived from the application "
        "secret and is never returned by any endpoint.\n\n"
        "Providers are created **disabled** unless `enabled` is set explicitly, so a "
        "half-configured provider cannot appear on the login screen."
    ),
)
async def create_identity_provider(
    payload: IdentityProviderCreate,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.IDP_MANAGE))],
) -> IdentityProviderResponse:
    existing = await session.execute(
        sa.select(IdentityProvider).where(IdentityProvider.slug == payload.slug)
    )
    if existing.unique().scalar_one_or_none() is not None:
        raise AlreadyExistsError("Identity provider", "slug", payload.slug)

    # Admin-gated, but still a server-side fetch to a supplied host.
    check_outbound_url(payload.issuer)

    provider = IdentityProvider(
        slug=payload.slug,
        name=payload.name,
        issuer=payload.issuer,
        client_id=payload.client_id,
        client_secret_encrypted=idp_secrets.encrypt(payload.client_secret),
        scopes=payload.scopes,
        role_mapping=payload.role_mapping,
        default_role=payload.default_role,
        auto_provision=payload.auto_provision,
        allowed_domains=payload.allowed_domains,
        enabled=payload.enabled,
        authorization_endpoint=payload.authorization_endpoint,
        token_endpoint=payload.token_endpoint,
        userinfo_endpoint=payload.userinfo_endpoint,
        jwks_uri=payload.jwks_uri,
    )
    session.add(provider)
    await session.flush()
    return IdentityProviderResponse.model_validate(_provider_dict(provider))


@router.patch(
    "/admin/identity-providers/{provider_id}",
    response_model=IdentityProviderResponse,
    summary="Update an identity provider",
)
async def update_identity_provider(
    provider_id: uuid.UUID,
    payload: IdentityProviderUpdate,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.IDP_MANAGE))],
) -> IdentityProviderResponse:
    provider = await session.get(IdentityProvider, provider_id)
    if provider is None or provider.deleted_at is not None:
        raise NotFoundError("Identity provider", provider_id)

    data = payload.model_dump(exclude_unset=True)
    secret = data.pop("client_secret", None)
    if secret:
        provider.client_secret_encrypted = idp_secrets.encrypt(secret)
    for field, value in data.items():
        setattr(provider, field, value)
    # Configuration changes can invalidate cached discovery metadata.
    provider.discovery_cache = {}
    provider.discovery_fetched_at = None
    await session.flush()
    return IdentityProviderResponse.model_validate(_provider_dict(provider))


@router.post(
    "/admin/identity-providers/{provider_id}/test",
    response_model=MessageResponse,
    summary="Test a provider's discovery document",
    description=(
        "Fetches `/.well-known/openid-configuration` and reports which endpoints were "
        "resolved. Run this before enabling a provider."
    ),
)
async def test_identity_provider(
    provider_id: uuid.UUID,
    session: DbSession,
    sso: SSOServiceDep,
    _: Annotated[Any, Depends(require(Permission.IDP_MANAGE))],
) -> MessageResponse:
    provider = await session.get(IdentityProvider, provider_id)
    if provider is None or provider.deleted_at is not None:
        raise NotFoundError("Identity provider", provider_id)

    document = await sso.discover(provider, force=True)
    found = [
        name
        for name in ("authorization_endpoint", "token_endpoint", "jwks_uri", "userinfo_endpoint")
        if document.get(name)
    ]
    return MessageResponse(
        message=f"Discovery succeeded for '{provider.slug}'",
        detail=f"Resolved: {', '.join(found) if found else 'nothing usable'}. "
        f"Redirect URI to register with the provider: {sso.redirect_uri(provider)}",
    )


@router.delete(
    "/admin/identity-providers/{provider_id}",
    response_model=MessageResponse,
    summary="Remove an identity provider",
    description=(
        "Soft-deleted. Users provisioned through it keep their accounts but can no longer "
        "sign in via this provider."
    ),
)
async def delete_identity_provider(
    provider_id: uuid.UUID,
    session: DbSession,
    _: Annotated[Any, Depends(require(Permission.IDP_MANAGE))],
) -> MessageResponse:
    provider = await session.get(IdentityProvider, provider_id)
    if provider is None or provider.deleted_at is not None:
        raise NotFoundError("Identity provider", provider_id)
    provider.deleted_at = utcnow()
    provider.enabled = False
    await session.flush()
    return MessageResponse(message=f"Identity provider '{provider.slug}' removed")
