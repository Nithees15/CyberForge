# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Authentication: login, refresh-token rotation, logout, password changes.

Implements ADR-0005 (rotating single-use refresh tokens with family revocation)
and ADR-0006 (httpOnly cookie + double-submit CSRF for browsers, bearer for API
clients).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NoReturn

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import (
    AlreadyExistsError,
    AuthenticationError,
    InactiveUserError,
    InvalidCredentialsError,
    MfaInvalidError,
    MfaRequiredError,
    PermissionDeniedError,
    TokenInvalidError,
)
from app.core.logging import get_logger
from app.core.metrics import record_auth_event
from app.core.permissions import Role
from app.core.security import (
    create_access_token,
    generate_csrf_token,
    generate_opaque_token,
    hash_opaque_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)
from app.db.base import utcnow
from app.models.enums import AuditAction, AuditResult
from app.models.user import RefreshToken, User
from app.repositories.user import RefreshTokenRepository, UserRepository
from app.schemas.auth import RegisterRequest
from app.services.audit_service import AuditService, RequestContext

logger = get_logger(__name__)

#: Consecutive failures before an account is temporarily locked.
FAILED_LOGIN_THRESHOLD = 8
ACCOUNT_LOCK_MINUTES = 15

#: Multiplier applied to the refresh TTL when "remember me" is selected.
REMEMBER_ME_MULTIPLIER = 2


@dataclass(slots=True)
class AuthResult:
    """Outcome of a successful login or refresh."""

    user: User
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime
    csrf_token: str

    @property
    def expires_in(self) -> int:
        return max(int((self.access_expires_at - utcnow()).total_seconds()), 0)


class AuthService:
    """Owns every credential-handling path."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.users = UserRepository(session)
        self.tokens = RefreshTokenRepository(session)
        self.audit = AuditService(session)

    # --------------------------------------------------------------- helpers
    async def _persist_and_raise(self, error: Exception) -> NoReturn:
        """Commit security bookkeeping, then raise.

        Failed-login counters, account lockouts, refresh-token-theft revocations
        and denial audit records are all written on paths that end in an
        exception. The request-scoped session rolls back on *any* exception, so
        without an explicit commit here every one of those writes would be
        silently discarded — brute-force lockout would never engage and token
        theft would not be contained. This commit is deliberate.
        """
        await self.session.commit()
        raise error

    def _refresh_ttl(self, *, remember_me: bool) -> timedelta:
        seconds = self.settings.refresh_token_ttl_seconds
        if remember_me:
            seconds *= REMEMBER_ME_MULTIPLIER
        return timedelta(seconds=seconds)

    async def _issue_tokens(
        self,
        user: User,
        *,
        family_id: uuid.UUID | None = None,
        remember_me: bool = False,
        request: RequestContext | None = None,
    ) -> AuthResult:
        """Mint an access token plus a fresh refresh token in a token family."""
        request = request or RequestContext.empty()
        family = family_id or uuid.uuid4()

        raw_refresh = generate_opaque_token()
        expires_at = utcnow() + self._refresh_ttl(remember_me=remember_me)

        refresh_row = RefreshToken(
            user_id=user.id,
            token_hash=hash_opaque_token(raw_refresh),
            family_id=family,
            expires_at=expires_at,
            user_agent=(request.user_agent or "")[:400] or None,
            ip_address=request.ip_address,
        )
        self.session.add(refresh_row)
        await self.session.flush()

        access_token, access_expires_at = create_access_token(
            user.id,
            role=user.role,
            scopes=sorted(p.value for p in user.permissions),
            session_id=str(family),
            settings=self.settings,
        )

        return AuthResult(
            user=user,
            access_token=access_token,
            access_expires_at=access_expires_at,
            refresh_token=raw_refresh,
            refresh_expires_at=expires_at,
            csrf_token=generate_csrf_token(),
        )

    # ----------------------------------------------------------------- login
    async def authenticate(
        self,
        identifier: str,
        password: str,
        *,
        remember_me: bool = False,
        mfa_code: str | None = None,
        request: RequestContext | None = None,
    ) -> AuthResult:
        """Verify credentials and start a session.

        Failure modes are deliberately indistinguishable to the caller (unknown
        user vs. wrong password both yield ``InvalidCredentialsError``) so the
        endpoint cannot be used to enumerate accounts. A dummy hash is verified
        for unknown users to keep the response time comparable.

        When the account enforces a second factor, ``mfa_code`` must be supplied
        and valid. The check happens after the password and before any token is
        minted, so a missing or wrong code never produces a usable session.
        """
        user = await self.users.get_by_identifier(identifier)

        if user is None:
            # Constant-ish work for unknown accounts — prevents timing oracles.
            verify_password(password, _DUMMY_HASH)
            record_auth_event("login", success=False)
            await self.audit.record(
                AuditAction.AUTH_LOGIN_FAILED,
                result=AuditResult.FAILURE,
                message=f"Unknown identifier '{identifier[:64]}'",
                request=request,
            )
            await self._persist_and_raise(InvalidCredentialsError())

        if user.is_locked:
            record_auth_event("login", success=False)
            await self.audit.record(
                AuditAction.AUTH_LOGIN_FAILED,
                actor=user,
                result=AuditResult.DENIED,
                message="Account is temporarily locked after repeated failures",
                request=request,
            )
            await self._persist_and_raise(
                AuthenticationError(
                    "This account is temporarily locked after too many failed sign-in attempts. "
                    f"Try again after {user.locked_until:%H:%M UTC}."
                    if user.locked_until
                    else "This account is temporarily locked."
                )
            )

        if not verify_password(password, user.hashed_password):
            await self.users.register_failed_login(
                user, threshold=FAILED_LOGIN_THRESHOLD, lock_minutes=ACCOUNT_LOCK_MINUTES
            )
            record_auth_event("login", success=False)
            await self.audit.record(
                AuditAction.AUTH_LOGIN_FAILED,
                actor=user,
                result=AuditResult.FAILURE,
                message=f"Incorrect password (attempt {user.failed_login_count})",
                request=request,
            )
            await self._persist_and_raise(InvalidCredentialsError())

        if not user.is_active:
            record_auth_event("login", success=False)
            await self.audit.record(
                AuditAction.AUTH_LOGIN_FAILED,
                actor=user,
                result=AuditResult.DENIED,
                message="Account is disabled",
                request=request,
            )
            await self._persist_and_raise(InactiveUserError())

        # Second factor. Checked only once the password is known good, so the
        # response cannot be used to discover which accounts have MFA enabled.
        from app.services.mfa_service import MfaService, mfa_is_required  # noqa: PLC0415

        if mfa_is_required(user, self.settings):
            if not mfa_code:
                await self._persist_and_raise(MfaRequiredError())
            # `verify` records its own audit entry and commits on failure.
            if not await MfaService(self.session, self.settings).verify(
                user, mfa_code, request=request
            ):
                await self._persist_and_raise(MfaInvalidError())

        # Transparently upgrade the stored hash if the parameters have changed.
        if password_needs_rehash(user.hashed_password):
            user.hashed_password = hash_password(password)
            logger.info("password_hash_upgraded", user_id=str(user.id))

        user.record_successful_login()
        await self.session.flush()

        result = await self._issue_tokens(user, remember_me=remember_me, request=request)
        record_auth_event("login", success=True)
        await self.audit.record(
            AuditAction.AUTH_LOGIN,
            actor=user,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message="Signed in",
            request=request,
        )
        return result

    async def issue_for_verified_user(
        self,
        user: User,
        *,
        method: str,
        remember_me: bool = False,
        request: RequestContext | None = None,
    ) -> AuthResult:
        """Start a session for a user whose identity was proven elsewhere.

        Used by single sign-on, where the identity provider — not this service —
        performed the credential check. Deliberately narrow: it takes a ``User``
        that a caller has already resolved, so it cannot be reached from any
        path that has not verified something.
        """
        if not user.is_active:
            await self._persist_and_raise(InactiveUserError())

        user.record_successful_login()
        await self.session.flush()

        result = await self._issue_tokens(user, remember_me=remember_me, request=request)
        record_auth_event("login", success=True)
        await self.audit.record(
            AuditAction.AUTH_LOGIN,
            actor=user,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message=f"Signed in via {method}",
            context={"method": method},
            request=request,
        )
        return result

    # --------------------------------------------------------------- refresh
    async def refresh(self, raw_token: str, *, request: RequestContext | None = None) -> AuthResult:
        """Rotate a refresh token.

        Reuse of an already-consumed token is treated as evidence of theft: the
        entire token family is revoked, which signs out both the attacker and
        the legitimate holder and surfaces the event in the audit trail.
        """
        token_hash = hash_opaque_token(raw_token)
        stored = await self.tokens.get_by_hash(token_hash)

        if stored is None:
            record_auth_event("refresh", success=False)
            raise TokenInvalidError("Refresh token is not recognised")

        if stored.is_used or stored.is_revoked:
            revoked = await self.tokens.revoke_family(
                stored.family_id, reason="refresh_token_reuse_detected"
            )
            record_auth_event("refresh_reuse", success=False)
            await self.audit.record(
                AuditAction.AUTH_REFRESH_REUSE_DETECTED,
                actor=stored.user,
                result=AuditResult.DENIED,
                resource_type="user",
                resource_id=stored.user_id,
                message=(
                    "A previously-used refresh token was presented. The whole token family "
                    f"was revoked ({revoked} tokens); all sessions from this login are signed out."
                ),
                context={"family_id": str(stored.family_id)},
                request=request,
            )
            logger.warning(
                "refresh_token_reuse_detected",
                user_id=str(stored.user_id),
                family_id=str(stored.family_id),
                revoked=revoked,
            )
            await self._persist_and_raise(
                TokenInvalidError(
                    "This session has been terminated because a refresh token was reused. "
                    "Please sign in again."
                )
            )

        if stored.is_expired:
            record_auth_event("refresh", success=False)
            raise TokenInvalidError("Refresh token has expired")

        user = await self.users.get(stored.user_id)
        if user is None or not user.is_active:
            await self.tokens.revoke_family(stored.family_id, reason="user_inactive")
            record_auth_event("refresh", success=False)
            await self._persist_and_raise(InactiveUserError())

        result = await self._issue_tokens(user, family_id=stored.family_id, request=request)

        # Consume the presented token and link it to its replacement.
        stored.used_at = utcnow()
        replacement = await self.tokens.get_by_hash(hash_opaque_token(result.refresh_token))
        if replacement is not None:
            stored.replaced_by_id = replacement.id
        await self.session.flush()

        record_auth_event("refresh", success=True)
        return result

    # ---------------------------------------------------------------- logout
    async def logout(
        self,
        raw_token: str | None,
        *,
        user: User | None = None,
        all_sessions: bool = False,
        request: RequestContext | None = None,
    ) -> int:
        """Revoke the current session, or every session for the user.

        Logout is idempotent — an unknown or already-revoked token still yields
        a successful response, because a client that cannot log out is worse
        than one that logs out twice.
        """
        revoked = 0
        if all_sessions and user is not None:
            revoked = await self.tokens.revoke_all_for_user(user.id, reason="logout_all")
        elif raw_token:
            stored = await self.tokens.get_by_hash(hash_opaque_token(raw_token))
            if stored is not None:
                revoked = await self.tokens.revoke_family(stored.family_id, reason="logout")
                user = user or stored.user

        if user is not None:
            await self.audit.record(
                AuditAction.AUTH_LOGOUT,
                actor=user,
                resource_type="user",
                resource_id=user.id,
                message=f"Signed out ({revoked} token(s) revoked)",
                context={"all_sessions": all_sessions},
                request=request,
            )
        record_auth_event("logout", success=True)
        return revoked

    # -------------------------------------------------------------- register
    async def register(
        self, payload: RegisterRequest, *, request: RequestContext | None = None
    ) -> User:
        """Create a self-service account.

        The first account ever created becomes the administrator; every
        subsequent self-registration gets the least-privileged useful role.
        """
        if await self.users.get_by_email(payload.email, include_deleted=True):
            raise AlreadyExistsError("User", "email", payload.email)
        if await self.users.get_by_username(payload.username, include_deleted=True):
            raise AlreadyExistsError("User", "username", payload.username)

        is_first_user = not await self.users.has_any_user()
        user = User(
            email=payload.email,
            username=payload.username,
            full_name=payload.full_name,
            hashed_password=hash_password(payload.password),
            role=Role.ADMINISTRATOR.value if is_first_user else Role.STUDENT.value,
            is_superuser=is_first_user,
            is_active=True,
            is_verified=is_first_user,
            password_changed_at=utcnow(),
        )
        self.session.add(user)
        await self.session.flush()

        await self.audit.record(
            AuditAction.USER_CREATED,
            actor=user,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message="Registered" + (" as the initial administrator" if is_first_user else ""),
            request=request,
        )
        return user

    # ------------------------------------------------------------- passwords
    async def change_password(
        self,
        user: User,
        current_password: str,
        new_password: str,
        *,
        request: RequestContext | None = None,
    ) -> int:
        """Change a password and sign out every other session.

        Revoking sessions is the point of a password change — leaving old
        refresh tokens valid would defeat it.
        """
        if not verify_password(current_password, user.hashed_password):
            await self.audit.record(
                AuditAction.AUTH_PASSWORD_CHANGED,
                actor=user,
                result=AuditResult.FAILURE,
                message="Current password did not match",
                request=request,
            )
            await self._persist_and_raise(InvalidCredentialsError("Current password is incorrect"))

        user.hashed_password = hash_password(new_password)
        user.password_changed_at = utcnow()
        await self.session.flush()

        revoked = await self.tokens.revoke_all_for_user(user.id, reason="password_changed")
        await self.audit.record(
            AuditAction.AUTH_PASSWORD_CHANGED,
            actor=user,
            resource_type="user",
            resource_id=user.id,
            message=f"Password changed; {revoked} session(s) revoked",
            request=request,
        )
        return revoked

    async def reset_password(
        self,
        target: User,
        new_password: str,
        *,
        actor: User,
        revoke_sessions: bool = True,
        request: RequestContext | None = None,
    ) -> int:
        """Administrator-initiated reset."""
        if target.id == actor.id:
            raise PermissionDeniedError(
                "Use the change-password endpoint to change your own password"
            )

        target.hashed_password = hash_password(new_password)
        target.password_changed_at = utcnow()
        target.failed_login_count = 0
        target.locked_until = None
        await self.session.flush()

        revoked = 0
        if revoke_sessions:
            revoked = await self.tokens.revoke_all_for_user(
                target.id, reason="admin_password_reset"
            )

        await self.audit.record(
            AuditAction.AUTH_PASSWORD_CHANGED,
            actor=actor,
            resource_type="user",
            resource_id=target.id,
            resource_label=target.username,
            message=f"Password reset by administrator; {revoked} session(s) revoked",
            request=request,
        )
        return revoked

    # -------------------------------------------------------------- sessions
    async def list_sessions(
        self, user: User, *, current_family: str | None = None
    ) -> list[dict[str, object]]:
        """Active sessions for the "signed-in devices" view."""
        tokens = await self.tokens.list_active_for_user(user.id)
        # Collapse a token family to one logical session — a family is one login.
        seen: dict[uuid.UUID, RefreshToken] = {}
        for token in tokens:
            existing = seen.get(token.family_id)
            if existing is None or token.created_at > existing.created_at:
                seen[token.family_id] = token
        return [
            {
                "id": str(token.family_id),
                "created_at": token.created_at,
                "expires_at": token.expires_at,
                "ip_address": token.ip_address,
                "user_agent": token.user_agent,
                "is_current": current_family is not None and str(token.family_id) == current_family,
            }
            for token in sorted(seen.values(), key=lambda t: t.created_at, reverse=True)
        ]

    async def revoke_session(
        self, user: User, family_id: str, *, request: RequestContext | None = None
    ) -> int:
        try:
            family_uuid = uuid.UUID(family_id)
        except ValueError as exc:
            raise TokenInvalidError("Invalid session identifier") from exc

        tokens = await self.tokens.list_active_for_user(user.id)
        if not any(token.family_id == family_uuid for token in tokens):
            # Do not reveal whether the session belongs to someone else.
            return 0

        revoked = await self.tokens.revoke_family(family_uuid, reason="session_revoked_by_user")
        await self.audit.record(
            AuditAction.AUTH_LOGOUT,
            actor=user,
            resource_type="session",
            resource_id=family_id,
            message="Session revoked by user",
            request=request,
        )
        return revoked

    async def purge_expired_tokens(self) -> int:
        return await self.tokens.purge_expired()


#: A real Argon2 digest of a random value, verified against when the supplied
#: identifier is unknown so login timing does not leak account existence.
_DUMMY_HASH = hash_password("cyberforge-timing-equaliser-do-not-use")
