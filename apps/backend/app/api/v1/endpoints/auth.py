# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Authentication endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from app.api.deps import (
    AuthRateLimit,
    AuthServiceDep,
    CurrentUser,
    RequestCtx,
    SettingsDep,
)
from app.core.config import Settings
from app.core.errors import TokenInvalidError
from app.core.permissions import ROLE_DESCRIPTIONS, Permission, describe_roles, permission_matrix
from app.schemas.auth import (
    CurrentUserResponse,
    LoginRequest,
    PasswordChangeRequest,
    PermissionMatrixResponse,
    RefreshRequest,
    RegisterRequest,
    RoleInfo,
    SessionInfo,
    TokenResponse,
)
from app.schemas.common import MessageResponse
from app.schemas.user import UserResponse
from app.services.auth_service import AuthResult

router = APIRouter(prefix="/auth", tags=["Authentication"])


def set_session_cookies(response: Response, result: AuthResult, settings: Settings) -> None:
    """Attach the refresh and CSRF cookies (ADR-0006).

    The refresh cookie is httpOnly and path-scoped to the auth endpoints, so it
    is not sent with ordinary API calls. The CSRF cookie is deliberately
    readable by JavaScript — the SPA must echo it in a header.
    """
    max_age = (
        int((result.refresh_expires_at - result.access_expires_at).total_seconds())
        + settings.access_token_ttl_seconds
    )

    response.set_cookie(
        settings.refresh_cookie_name,
        result.refresh_token,
        max_age=max_age,
        httponly=True,
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,
        path=f"{settings.api_v1_prefix}/auth",
    )
    response.set_cookie(
        settings.csrf_cookie_name,
        result.csrf_token,
        max_age=max_age,
        httponly=False,  # the SPA reads this and echoes it in X-CSRF-Token
        secure=settings.refresh_cookie_secure,
        samesite=settings.refresh_cookie_samesite,
        path="/",
    )


def _clear_session_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(settings.refresh_cookie_name, path=f"{settings.api_v1_prefix}/auth")
    response.delete_cookie(settings.csrf_cookie_name, path="/")


def _token_response(result: AuthResult, *, include_refresh: bool) -> TokenResponse:
    return TokenResponse(
        access_token=result.access_token,
        expires_in=result.expires_in,
        expires_at=result.access_expires_at,
        refresh_token=result.refresh_token if include_refresh else None,
        csrf_token=result.csrf_token,
    )


def _wants_cookies(request: Request) -> bool:
    """Browsers get cookies; scripted clients get tokens in the body.

    Detected via the ``X-Client-Type`` header (the SPA sets ``web``) with a
    sensible default: a request that looks like a browser navigation gets
    cookies, anything else does not.
    """
    client_type = request.headers.get("x-client-type", "").lower()
    if client_type == "web":
        return True
    if client_type in {"api", "cli", "script"}:
        return False
    accept = request.headers.get("accept", "")
    return "text/html" in accept or "sec-fetch-mode" in {k.lower() for k in request.headers}


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new account",
    description=(
        "Creates a self-service account. The **first** account created on a fresh installation "
        "becomes the administrator; all later registrations receive the `student` role."
    ),
    dependencies=[AuthRateLimit],
)
async def register(
    payload: RegisterRequest,
    auth: AuthServiceDep,
    request_ctx: RequestCtx,
) -> UserResponse:
    user = await auth.register(payload, request=request_ctx)
    return UserResponse.model_validate({**user.to_dict(), "id": str(user.id)})


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Sign in",
    description=(
        "Exchanges credentials for an access token.\n\n"
        "**Browsers** (send `X-Client-Type: web`) additionally receive an httpOnly refresh "
        "cookie and a readable CSRF cookie; the refresh token is *not* in the body.\n\n"
        "**API clients** receive `refresh_token` in the response body and should send it back "
        "to `/auth/refresh`."
    ),
    dependencies=[AuthRateLimit],
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    auth: AuthServiceDep,
    request_ctx: RequestCtx,
    settings: SettingsDep,
) -> TokenResponse:
    result = await auth.authenticate(
        payload.identifier,
        payload.password,
        remember_me=payload.remember_me,
        mfa_code=payload.mfa_code,
        request=request_ctx,
    )
    use_cookies = _wants_cookies(request)
    if use_cookies:
        set_session_cookies(response, result, settings)
    return _token_response(result, include_refresh=not use_cookies)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Rotate the refresh token",
    description=(
        "Issues a new access token and a new refresh token, invalidating the presented one.\n\n"
        "Presenting an already-used refresh token is treated as theft: the entire token family "
        "is revoked and the event is recorded in the audit trail."
    ),
    dependencies=[AuthRateLimit],
)
async def refresh(
    request: Request,
    response: Response,
    auth: AuthServiceDep,
    request_ctx: RequestCtx,
    settings: SettingsDep,
    payload: RefreshRequest | None = None,
) -> TokenResponse:
    raw_token = (payload.refresh_token if payload else None) or request.cookies.get(
        settings.refresh_cookie_name
    )
    if not raw_token:
        raise TokenInvalidError(
            "No refresh token was supplied in the request body or the session cookie"
        )

    result = await auth.refresh(raw_token, request=request_ctx)
    from_cookie = request.cookies.get(settings.refresh_cookie_name) == raw_token
    if from_cookie:
        set_session_cookies(response, result, settings)
    return _token_response(result, include_refresh=not from_cookie)


@router.post(
    "/logout",
    response_model=MessageResponse,
    summary="Sign out",
    description=(
        "Revokes the current session's refresh-token family. Idempotent — signing out twice "
        "is not an error. Pass `all_sessions=true` to sign out everywhere."
    ),
)
async def logout(
    request: Request,
    response: Response,
    auth: AuthServiceDep,
    user: CurrentUser,
    request_ctx: RequestCtx,
    settings: SettingsDep,
    all_sessions: bool = False,
) -> MessageResponse:
    raw_token = request.cookies.get(settings.refresh_cookie_name)
    revoked = await auth.logout(
        raw_token, user=user, all_sessions=all_sessions, request=request_ctx
    )
    _clear_session_cookies(response, settings)
    return MessageResponse(
        message="Signed out",
        detail=f"{revoked} refresh token(s) revoked",
    )


@router.get(
    "/me",
    response_model=CurrentUserResponse,
    summary="Current user and effective permissions",
    description=(
        "Returns the authenticated identity together with its resolved permission list. "
        "The frontend uses `permissions` to decide which actions to render."
    ),
)
async def me(user: CurrentUser) -> CurrentUserResponse:
    return CurrentUserResponse(
        id=str(user.id),
        email=user.email,
        username=user.username,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
        is_superuser=user.is_superuser,
        avatar_url=user.avatar_url,
        permissions=sorted(p.value for p in user.permissions),
        preferences=user.preferences,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


@router.post(
    "/change-password",
    response_model=MessageResponse,
    summary="Change your password",
    description=(
        "Requires the current password. On success **every** session is revoked, including "
        "this one — the client must sign in again."
    ),
    dependencies=[AuthRateLimit],
)
async def change_password(
    payload: PasswordChangeRequest,
    response: Response,
    auth: AuthServiceDep,
    user: CurrentUser,
    request_ctx: RequestCtx,
    settings: SettingsDep,
) -> MessageResponse:
    revoked = await auth.change_password(
        user, payload.current_password, payload.new_password, request=request_ctx
    )
    _clear_session_cookies(response, settings)
    return MessageResponse(
        message="Password changed",
        detail=f"{revoked} session(s) were signed out. Please sign in again.",
    )


@router.get(
    "/sessions",
    response_model=list[SessionInfo],
    summary="List active sessions",
    description="Every device or client currently holding a valid refresh token.",
)
async def list_sessions(
    request: Request,
    auth: AuthServiceDep,
    user: CurrentUser,
) -> list[SessionInfo]:
    current = getattr(request.state, "session_id", None)
    sessions = await auth.list_sessions(user, current_family=current)
    return [SessionInfo.model_validate(session) for session in sessions]


@router.delete(
    "/sessions/{session_id}",
    response_model=MessageResponse,
    summary="Revoke a session",
)
async def revoke_session(
    session_id: str,
    auth: AuthServiceDep,
    user: CurrentUser,
    request_ctx: RequestCtx,
) -> MessageResponse:
    revoked = await auth.revoke_session(user, session_id, request=request_ctx)
    return MessageResponse(
        message="Session revoked" if revoked else "No matching active session",
        detail=f"{revoked} token(s) revoked",
    )


@router.get(
    "/permissions",
    response_model=PermissionMatrixResponse,
    summary="Role → permission matrix",
    description=(
        "The full RBAC matrix. Published so clients can reason about capabilities without "
        "duplicating the rules (ADR-0007)."
    ),
)
async def permissions() -> PermissionMatrixResponse:
    return PermissionMatrixResponse(
        roles=permission_matrix(),
        all_permissions=sorted(p.value for p in Permission),
        descriptions={role.value: text for role, text in ROLE_DESCRIPTIONS.items()},
    )


@router.get(
    "/roles",
    response_model=list[RoleInfo],
    summary="Role catalogue",
)
async def roles() -> list[RoleInfo]:
    return [RoleInfo.model_validate(role) for role in describe_roles()]
