# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""FastAPI dependencies: authentication, authorisation and service injection.

Endpoints declare what they need; nothing constructs a service by hand. This is
where the two RBAC layers meet the HTTP boundary (ADR-0007):

    user: CurrentUser                                   # authenticated
    _: Annotated[None, Depends(require(Permission.X))]  # authorised
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import CacheBackend, get_cache
from app.core.config import Settings, get_settings
from app.core.errors import (
    AuthenticationError,
    InactiveUserError,
    NotFoundError,
    PermissionDeniedError,
    TokenInvalidError,
)
from app.core.logging import bind_request_context
from app.core.pagination import PageParams, page_params
from app.core.permissions import Permission
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.core.security import ACCESS_TOKEN_TYPE, TokenPayload, decode_token
from app.db.session import get_db
from app.models.lab import Lab
from app.models.user import User
from app.repositories.user import UserRepository
from app.services.audit_service import AuditService, RequestContext
from app.services.auth_service import AuthService
from app.services.container_service import ContainerService
from app.services.dashboard_service import DashboardService
from app.services.docker import DockerAdapter, get_docker
from app.services.engagement_service import EngagementService
from app.services.image_build_service import ImageBuildService
from app.services.lab_lifecycle import LabLifecycleService
from app.services.lab_service import LabService
from app.services.mfa_service import MfaService
from app.services.network_service import NetworkService
from app.services.plugin_service import PluginService
from app.services.quota_service import QuotaService
from app.services.registry_service import RegistryService
from app.services.report_service import ReportService
from app.services.resource_monitor import ResourceMonitor, get_resource_monitor
from app.services.scanner_service import ScannerService
from app.services.snapshot_service import SnapshotService
from app.services.sso_service import SSOService
from app.services.storage.service import StorageService
from app.services.user_service import UserService
from app.services.verify_service import VerifyService
from app.services.webhook_service import WebhookService

#: ``auto_error=False`` so a missing header produces our RFC 9457 problem
#: response rather than Starlette's bare ``{"detail": ...}``.
bearer_scheme = HTTPBearer(auto_error=False, description="JWT access token")

DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
CacheDep = Annotated[CacheBackend, Depends(get_cache)]
DockerDep = Annotated[DockerAdapter, Depends(get_docker)]
MonitorDep = Annotated[ResourceMonitor, Depends(get_resource_monitor)]
RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]
Pagination = Annotated[PageParams, Depends(page_params)]


# --------------------------------------------------------------- request ctx


def get_request_context(request: Request) -> RequestContext:
    """Capture ambient request data for audit records."""
    forwarded = request.headers.get("x-forwarded-for")
    ip = (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else None)
    )
    return RequestContext(
        ip_address=ip,
        user_agent=request.headers.get("user-agent"),
        request_id=getattr(request.state, "request_id", None),
    )


RequestCtx = Annotated[RequestContext, Depends(get_request_context)]


# ------------------------------------------------------------ authentication


async def get_token_payload(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    settings: SettingsDep,
) -> TokenPayload:
    """Decode the bearer access token."""
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("An access token is required to use this endpoint")
    payload = decode_token(
        credentials.credentials, expected_type=ACCESS_TOKEN_TYPE, settings=settings
    )
    request.state.token_payload = payload
    return payload


async def get_current_user(
    request: Request,
    payload: Annotated[TokenPayload, Depends(get_token_payload)],
    session: DbSession,
) -> User:
    """Resolve the authenticated user.

    The token is re-checked against the database on every request rather than
    trusted wholesale: an account deactivated or deleted mid-session must lose
    access immediately, not when its 15-minute token expires.
    """
    repo = UserRepository(session)
    user = await repo.get(payload.user_id)
    if user is None:
        raise TokenInvalidError("The account this token belongs to no longer exists")
    if not user.is_active:
        raise InactiveUserError()

    request.state.user_id = str(user.id)
    request.state.session_id = payload.session_id
    bind_request_context(user_id=str(user.id), username=user.username)
    return user


async def get_optional_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: DbSession,
    settings: SettingsDep,
) -> User | None:
    """Resolve the user when a token is present, otherwise ``None``.

    Used by endpoints that serve both authenticated and public callers, such as
    the lab list (which shows PUBLIC labs to anonymous visitors).

    **Optional means "credentials may be absent", not "credentials may be
    wrong".** No header at all is an anonymous caller and gets the public view.
    A header carrying an expired or invalid token is a caller who *tried* to
    authenticate and failed, and is told so.

    Swallowing that produced a silently wrong answer rather than an error: an
    expired token made `GET /labs` return an empty list, which reads as "you
    have no labs" instead of "you are not signed in". `cyberforge lab ls`
    printed `No labs.` against a database holding five, and the CLI's
    refresh-on-expiry never fired because there was no failure to react to.

    Safe to raise here because `bearer_scheme` reads the `Authorization` header
    only. Nothing sends one by accident, so there is no stale-cookie case where
    an ordinary anonymous visitor would start seeing 401s.
    """
    if credentials is None or not credentials.credentials:
        return None

    payload = decode_token(
        credentials.credentials, expected_type=ACCESS_TOKEN_TYPE, settings=settings
    )
    user = await UserRepository(session).get(payload.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("The account for this token no longer exists or is disabled")

    request.state.user_id = str(user.id)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]


# ------------------------------------------------------------- authorisation


def require(
    *permissions: Permission, require_all: bool = True
) -> Callable[..., Coroutine[Any, Any, User]]:
    """Build a dependency enforcing one or more permissions.

    Denials are audited — an authorisation failure is a security event, and a
    pattern of them is exactly what an operator needs to see.
    """

    async def dependency(
        user: CurrentUser,
        session: DbSession,
        request_ctx: RequestCtx,
        request: Request,
    ) -> User:
        granted = user.permissions
        ok = (
            all(p in granted for p in permissions)
            if require_all
            else any(p in granted for p in permissions)
        )
        if not ok:
            missing = [p.value for p in permissions if p not in granted]
            await AuditService(session).record_denied(
                "authz.denied",
                actor=user,
                reason=f"Missing permission(s): {', '.join(missing)} for {request.url.path}",
                resource_type="endpoint",
                resource_id=request.url.path,
                request=request_ctx,
            )
            # Commit before raising: the request-scoped session rolls back on
            # any exception, which would otherwise discard the very record that
            # makes a denial visible to an operator.
            await session.commit()
            raise PermissionDeniedError(
                f"This action requires the '{missing[0]}' permission",
                required=missing[0],
            )
        return user

    return dependency


def require_any(*permissions: Permission) -> Callable[..., Coroutine[Any, Any, User]]:
    return require(*permissions, require_all=False)


async def require_superuser(user: CurrentUser) -> User:
    if not user.is_superuser and user.role != "administrator":
        raise PermissionDeniedError("This action requires administrator rights")
    return user


AdminUser = Annotated[User, Depends(require_superuser)]


# --------------------------------------------------------- service injection


async def get_auth_service(session: DbSession, settings: SettingsDep) -> AuthService:
    return AuthService(session, settings)


async def get_user_service(session: DbSession, settings: SettingsDep) -> UserService:
    return UserService(session, settings)


async def get_lab_service(session: DbSession, settings: SettingsDep) -> LabService:
    return LabService(session, settings)


async def get_lifecycle_service(
    session: DbSession, docker: DockerDep, monitor: MonitorDep, settings: SettingsDep
) -> LabLifecycleService:
    return LabLifecycleService(session, docker, monitor, settings)


async def get_snapshot_service(
    session: DbSession, docker: DockerDep, settings: SettingsDep
) -> SnapshotService:
    return SnapshotService(session, docker, StorageService(session, settings=settings), settings)


async def get_network_service(
    session: DbSession, docker: DockerDep, settings: SettingsDep
) -> NetworkService:
    return NetworkService(session, docker, settings)


async def get_container_service(
    session: DbSession, docker: DockerDep, settings: SettingsDep
) -> ContainerService:
    return ContainerService(session, docker, settings)


async def get_storage_service(session: DbSession, settings: SettingsDep) -> StorageService:
    return StorageService(session, settings=settings)


async def get_report_service(
    session: DbSession, monitor: MonitorDep, settings: SettingsDep
) -> ReportService:
    return ReportService(session, StorageService(session, settings=settings), monitor, settings)


async def get_plugin_service(session: DbSession, settings: SettingsDep) -> PluginService:
    return PluginService(session, settings=settings)


async def get_dashboard_service(
    session: DbSession, docker: DockerDep, monitor: MonitorDep, settings: SettingsDep
) -> DashboardService:
    return DashboardService(session, docker, monitor, settings)


async def get_registry_service(cache: CacheDep, settings: SettingsDep) -> RegistryService:
    """Registry search. Cache-backed and stateless — no database session."""
    return RegistryService(cache, settings)


RegistryServiceDep = Annotated[RegistryService, Depends(get_registry_service)]


async def get_image_build_service(
    session: DbSession, docker: DockerDep, settings: SettingsDep
) -> ImageBuildService:
    return ImageBuildService(session, docker, settings)


ImageBuildServiceDep = Annotated[ImageBuildService, Depends(get_image_build_service)]


async def get_verify_service(
    session: DbSession, docker: DockerDep, settings: SettingsDep
) -> VerifyService:
    return VerifyService(session, docker, settings)


VerifyServiceDep = Annotated[VerifyService, Depends(get_verify_service)]


async def get_audit_service(session: DbSession) -> AuditService:
    return AuditService(session)


async def get_mfa_service(session: DbSession, settings: SettingsDep) -> MfaService:
    return MfaService(session, settings)


async def get_sso_service(session: DbSession, settings: SettingsDep) -> SSOService:
    return SSOService(session, settings)


async def get_quota_service(session: DbSession, settings: SettingsDep) -> QuotaService:
    return QuotaService(session, settings)


async def get_webhook_service(session: DbSession, settings: SettingsDep) -> WebhookService:
    return WebhookService(session, settings)


async def get_scanner_service(session: DbSession, settings: SettingsDep) -> ScannerService:
    return ScannerService(session, settings=settings)


async def get_engagement_service(session: DbSession, settings: SettingsDep) -> EngagementService:
    return EngagementService(session, settings)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
UserServiceDep = Annotated[UserService, Depends(get_user_service)]
LabServiceDep = Annotated[LabService, Depends(get_lab_service)]
LifecycleServiceDep = Annotated[LabLifecycleService, Depends(get_lifecycle_service)]
SnapshotServiceDep = Annotated[SnapshotService, Depends(get_snapshot_service)]
NetworkServiceDep = Annotated[NetworkService, Depends(get_network_service)]
ContainerServiceDep = Annotated[ContainerService, Depends(get_container_service)]
StorageServiceDep = Annotated[StorageService, Depends(get_storage_service)]
ReportServiceDep = Annotated[ReportService, Depends(get_report_service)]
PluginServiceDep = Annotated[PluginService, Depends(get_plugin_service)]
DashboardServiceDep = Annotated[DashboardService, Depends(get_dashboard_service)]
AuditServiceDep = Annotated[AuditService, Depends(get_audit_service)]
MfaServiceDep = Annotated[MfaService, Depends(get_mfa_service)]
SSOServiceDep = Annotated[SSOService, Depends(get_sso_service)]
QuotaServiceDep = Annotated[QuotaService, Depends(get_quota_service)]
WebhookServiceDep = Annotated[WebhookService, Depends(get_webhook_service)]
ScannerServiceDep = Annotated[ScannerService, Depends(get_scanner_service)]
EngagementServiceDep = Annotated[EngagementService, Depends(get_engagement_service)]


# ------------------------------------------------------------ resource loading


async def get_lab_or_404(
    lab_id: uuid.UUID,
    labs: LabServiceDep,
    user: OptionalUser,
) -> Lab:
    """Load a lab, applying visibility rules."""
    return await labs.get(lab_id, user=user)


LabDep = Annotated[Lab, Depends(get_lab_or_404)]


async def get_owned_lab(
    lab_id: uuid.UUID,
    labs: LabServiceDep,
    user: CurrentUser,
) -> Lab:
    """Load a lab the caller is allowed to modify."""
    lab = await labs.get(lab_id, user=user)
    labs.ensure_can_modify(lab, user)
    return lab


OwnedLabDep = Annotated[Lab, Depends(get_owned_lab)]


# ---------------------------------------------------------------- rate limits


def rate_limit(tier: str) -> Callable[..., Coroutine[Any, Any, None]]:
    """Apply an endpoint-specific rate-limit tier on top of the global one."""

    async def dependency(request: Request, limiter: RateLimiterDep, cache: CacheDep) -> None:
        forwarded = request.headers.get("x-forwarded-for")
        ip = (
            forwarded.split(",")[0].strip()
            if forwarded
            else (request.client.host if request.client else "unknown")
        )
        identity = getattr(request.state, "user_id", None) or f"ip:{ip}"
        await limiter.enforce(identity, tier=tier, cache=cache)

    return dependency


AuthRateLimit = Depends(rate_limit("auth"))


# --------------------------------------------------------------------- utils


# `db_session` used to live here as a hand-rolled wrapper around `get_db`. It
# had no callers, and it bypassed the `request.state.db` registration that
# `UnitOfWorkMiddleware` needs — so anything adopting it would have silently
# reverted to committing after the response. Use `DbSession` above.


def parse_uuid(value: str, *, field: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise NotFoundError(field, value) from exc
