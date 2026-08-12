# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Multi-factor authentication (TOTP) and recovery codes.

Design points that matter:

* **Two-phase enrolment.** Creating a method does not enable it. The user must
  submit a valid code first, proving the secret reached their authenticator.
  An unconfirmed method never satisfies a challenge — otherwise beginning
  enrolment would weaken the account.
* **Replay protection.** TOTP codes are valid for a whole time step, so the
  same code works twice within one window. The last accepted counter is stored
  and re-use is rejected.
* **Secrets encrypted at rest.** A database dump alone must not let an attacker
  mint valid codes (see ``app.core.crypto``).
* **Recovery codes are credentials.** They bypass the second factor entirely,
  so they are hashed, single-use, and their use is audited.
"""

from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from dataclasses import dataclass

import pyotp
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.crypto import totp_secrets
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.metrics import record_auth_event
from app.db.base import utcnow
from app.models.enums import AuditAction, AuditResult
from app.models.identity import MfaMethod, RecoveryCode
from app.models.user import User
from app.services.audit_service import AuditService, RequestContext

logger = get_logger(__name__)

RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_BYTES = 5  # 10 hex characters
TOTP_PERIOD_SECONDS = 30
#: One step of clock skew either side. Wider windows meaningfully weaken TOTP.
TOTP_VALID_WINDOW = 1
MAX_MFA_ATTEMPTS = 8


@dataclass(slots=True)
class EnrolmentChallenge:
    """Returned once, at enrolment. The secret is never retrievable again."""

    method_id: uuid.UUID
    secret: str
    provisioning_uri: str
    recovery_codes: list[str]


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().replace("-", "").upper().encode("utf-8")).hexdigest()


def _format_recovery_code(raw: str) -> str:
    """``A1B2C3D4E5`` → ``A1B2-C3D4-E5`` for legibility when written down."""
    upper = raw.upper()
    return "-".join(upper[i : i + 4] for i in range(0, len(upper), 4))


class MfaService:
    """Enrolment, verification and recovery."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.audit = AuditService(session)

    # ------------------------------------------------------------- enrolment
    async def begin_enrolment(
        self, user: User, *, label: str | None = None, request: RequestContext | None = None
    ) -> EnrolmentChallenge:
        """Create an unconfirmed TOTP method and issue recovery codes."""
        existing = await self.session.execute(
            select(MfaMethod).where(MfaMethod.user_id == user.id, MfaMethod.kind == "totp")
        )
        current = existing.unique().scalar_one_or_none()
        if current is not None and current.is_confirmed:
            raise ConflictError(
                "TOTP is already enrolled for this account. Remove the existing method first.",
                code="mfa_already_enrolled",
            )
        if current is not None:
            # Restarting an abandoned enrolment replaces the unconfirmed method.
            await self.session.delete(current)
            await self.session.flush()

        secret = pyotp.random_base32()
        method = MfaMethod(
            user_id=user.id,
            kind="totp",
            label=label or "Authenticator app",
            secret_encrypted=totp_secrets.encrypt(secret),
        )
        self.session.add(method)

        codes = await self._issue_recovery_codes(user)
        await self.session.flush()

        provisioning_uri = pyotp.TOTP(secret).provisioning_uri(
            name=user.email, issuer_name=self.settings.project_name
        )

        await self.audit.record(
            "auth.mfa_enrolment_started",
            actor=user,
            resource_type="user",
            resource_id=user.id,
            message="TOTP enrolment started (unconfirmed)",
            request=request,
        )
        return EnrolmentChallenge(
            method_id=method.id,
            secret=secret,
            provisioning_uri=provisioning_uri,
            recovery_codes=codes,
        )

    async def confirm_enrolment(
        self, user: User, code: str, *, request: RequestContext | None = None
    ) -> MfaMethod:
        """Activate a pending method by proving possession of the secret."""
        method = await self._get_method(user, confirmed=False)
        if method is None:
            raise NotFoundError("Pending MFA enrolment")

        if not self._verify_code(method, code):
            method.failed_attempts += 1
            await self.audit.record(
                "auth.mfa_enrolment_failed",
                actor=user,
                result=AuditResult.FAILURE,
                message="Incorrect code during enrolment",
                request=request,
            )
            await self.session.commit()
            raise BadRequestError(
                "That code is not valid. Check your device clock and try again.",
                code="mfa_invalid_code",
            )

        method.confirmed_at = utcnow()
        method.failed_attempts = 0
        user.mfa_required = True
        await self.session.flush()

        record_auth_event("mfa_enrolled", success=True)
        await self.audit.record(
            AuditAction.AUTH_PASSWORD_CHANGED,
            actor=user,
            resource_type="user",
            resource_id=user.id,
            message="TOTP enrolment confirmed; MFA is now required for this account",
            request=request,
        )
        return method

    # ---------------------------------------------------------- verification
    async def verify(self, user: User, code: str, *, request: RequestContext | None = None) -> bool:
        """Verify a TOTP code or a recovery code.

        Returns False rather than raising, so the caller decides how to surface
        a failure (login flow versus step-up flow differ).
        """
        method = await self._get_method(user, confirmed=True)

        if method is not None and method.failed_attempts >= MAX_MFA_ATTEMPTS:
            await self.audit.record(
                "auth.mfa_locked",
                actor=user,
                result=AuditResult.DENIED,
                message="Too many failed MFA attempts",
                request=request,
            )
            await self.session.commit()
            return False

        if method is not None and self._verify_code(method, code):
            method.last_used_at = utcnow()
            method.failed_attempts = 0
            method.last_counter = self._current_counter()
            await self.session.flush()
            record_auth_event("mfa_verify", success=True)
            return True

        # Fall back to a recovery code. Checked second so a valid TOTP code is
        # never able to consume a recovery code by accident.
        if await self._consume_recovery_code(user, code, request=request):
            return True

        if method is not None:
            method.failed_attempts += 1
        record_auth_event("mfa_verify", success=False)
        await self.audit.record(
            "auth.mfa_failed",
            actor=user,
            result=AuditResult.FAILURE,
            message="Incorrect MFA code",
            request=request,
        )
        await self.session.commit()
        return False

    def _current_counter(self) -> int:
        return int(time.time()) // TOTP_PERIOD_SECONDS

    def _verify_code(self, method: MfaMethod, code: str) -> bool:
        cleaned = code.strip().replace(" ", "")
        if not cleaned.isdigit():
            return False

        counter = self._current_counter()
        # Reject a code already used in this window — TOTP codes are valid for
        # a whole step, so without this the same code works twice.
        if method.last_counter is not None and counter <= method.last_counter:
            logger.warning("mfa_code_replay_rejected", user_id=str(method.user_id))
            return False

        secret = totp_secrets.decrypt(method.secret_encrypted)
        return bool(
            pyotp.TOTP(secret, interval=TOTP_PERIOD_SECONDS).verify(
                cleaned, valid_window=TOTP_VALID_WINDOW
            )
        )

    # ------------------------------------------------------- recovery codes
    async def _issue_recovery_codes(self, user: User) -> list[str]:
        await self.session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
        codes: list[str] = []
        for _ in range(RECOVERY_CODE_COUNT):
            raw = secrets.token_hex(RECOVERY_CODE_BYTES).upper()
            codes.append(_format_recovery_code(raw))
            self.session.add(RecoveryCode(user_id=user.id, code_hash=_hash_code(raw)))
        await self.session.flush()
        return codes

    async def regenerate_recovery_codes(
        self, user: User, *, request: RequestContext | None = None
    ) -> list[str]:
        """Replace all recovery codes. Previously-issued codes stop working."""
        codes = await self._issue_recovery_codes(user)
        await self.audit.record(
            "auth.mfa_recovery_codes_regenerated",
            actor=user,
            resource_type="user",
            resource_id=user.id,
            message=f"{len(codes)} recovery codes issued; previous codes invalidated",
            request=request,
        )
        return codes

    async def _consume_recovery_code(
        self, user: User, code: str, *, request: RequestContext | None = None
    ) -> bool:
        digest = _hash_code(code)
        result = await self.session.execute(
            select(RecoveryCode).where(
                RecoveryCode.user_id == user.id,
                RecoveryCode.code_hash == digest,
                RecoveryCode.used_at.is_(None),
            )
        )
        recovery = result.unique().scalar_one_or_none()
        if recovery is None:
            return False

        recovery.used_at = utcnow()
        recovery.used_ip = request.ip_address if request else None
        await self.session.flush()

        remaining = await self.count_unused_recovery_codes(user)
        record_auth_event("mfa_recovery", success=True)
        await self.audit.record(
            "auth.mfa_recovery_code_used",
            actor=user,
            resource_type="user",
            resource_id=user.id,
            message=f"Recovery code used; {remaining} remaining",
            request=request,
        )
        logger.warning("mfa_recovery_code_used", user_id=str(user.id), remaining=remaining)
        return True

    async def count_unused_recovery_codes(self, user: User) -> int:
        from sqlalchemy import func  # noqa: PLC0415

        result = await self.session.execute(
            select(func.count())
            .select_from(RecoveryCode)
            .where(RecoveryCode.user_id == user.id, RecoveryCode.used_at.is_(None))
        )
        return int(result.scalar_one())

    # -------------------------------------------------------------- removal
    async def disable(
        self, user: User, *, actor: User, request: RequestContext | None = None
    ) -> None:
        """Remove MFA entirely. Always audited — this weakens an account."""
        await self.session.execute(delete(MfaMethod).where(MfaMethod.user_id == user.id))
        await self.session.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
        user.mfa_required = False
        await self.session.flush()

        await self.audit.record(
            "auth.mfa_disabled",
            actor=actor,
            result=AuditResult.SUCCESS,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message=(
                "MFA disabled"
                + (" by an administrator" if actor.id != user.id else " by the account holder")
            ),
            request=request,
        )
        logger.warning("mfa_disabled", user_id=str(user.id), by=str(actor.id))

    # -------------------------------------------------------------- helpers
    async def _get_method(self, user: User, *, confirmed: bool) -> MfaMethod | None:
        statement = select(MfaMethod).where(MfaMethod.user_id == user.id, MfaMethod.kind == "totp")
        statement = statement.where(
            MfaMethod.confirmed_at.is_not(None) if confirmed else MfaMethod.confirmed_at.is_(None)
        )
        result = await self.session.execute(statement.limit(1))
        return result.unique().scalar_one_or_none()

    async def status(self, user: User) -> dict[str, object]:
        method = await self._get_method(user, confirmed=True)
        pending = await self._get_method(user, confirmed=False)
        return {
            "enabled": method is not None,
            "enrolment_pending": pending is not None,
            "required": user.mfa_required,
            "label": method.label if method else None,
            "last_used_at": method.last_used_at if method else None,
            "recovery_codes_remaining": await self.count_unused_recovery_codes(user),
        }


def mfa_is_required(user: User, settings: Settings | None = None) -> bool:
    """Whether this user must complete a second factor.

    Break-glass accounts are exempt by design (ADR-0019): they exist precisely
    so a misconfigured IdP or a lost authenticator cannot lock every operator
    out. Their use is alerted on instead.
    """
    settings = settings or get_settings()
    if user.is_break_glass:
        return False
    if user.mfa_required:
        return True
    if settings.mfa_enforce_for_admins and (user.is_superuser or user.role == "administrator"):
        return True
    return bool(settings.mfa_required_globally)
