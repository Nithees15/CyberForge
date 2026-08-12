# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Multi-factor authentication endpoints.

Enrolment is two-phase on purpose: ``/begin`` creates an *unconfirmed* method
and returns the secret once, ``/confirm`` activates it only after the user
proves possession by submitting a working code. Without that second step a user
who mis-scans a QR code would lock themselves out of their own account.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status

from app.api.deps import (
    AuthRateLimit,
    CurrentUser,
    DbSession,
    MfaServiceDep,
    RequestCtx,
    SettingsDep,
    require,
)
from app.core.errors import MfaInvalidError, NotFoundError
from app.core.permissions import Permission
from app.models.user import User
from app.schemas.common import MessageResponse
from app.schemas.enterprise import (
    MfaBeginRequest,
    MfaCodeRequest,
    MfaEnrolmentResponse,
    MfaStatusResponse,
)
from app.services.mfa_service import mfa_is_required

router = APIRouter(prefix="/auth/mfa", tags=["Multi-factor authentication"])


@router.get(
    "",
    response_model=MfaStatusResponse,
    summary="Your MFA status",
    description=(
        "Whether a second factor is enrolled, whether an enrolment is half-finished, "
        "whether policy requires one, and how many recovery codes remain."
    ),
)
async def mfa_status(
    user: CurrentUser, mfa: MfaServiceDep, settings: SettingsDep
) -> MfaStatusResponse:
    state = await mfa.status(user)
    state["required"] = state["required"] or mfa_is_required(user, settings)
    return MfaStatusResponse.model_validate(state)


@router.post(
    "/enrol",
    response_model=MfaEnrolmentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Start TOTP enrolment",
    description=(
        "Generates a TOTP secret and a set of single-use recovery codes.\n\n"
        "**The secret and the recovery codes are returned exactly once.** They are stored "
        "encrypted and hashed respectively and cannot be retrieved again. The method is not "
        "active until `/auth/mfa/confirm` succeeds."
    ),
    dependencies=[AuthRateLimit],
)
async def begin_enrolment(
    payload: MfaBeginRequest,
    user: CurrentUser,
    mfa: MfaServiceDep,
    request_ctx: RequestCtx,
) -> MfaEnrolmentResponse:
    challenge = await mfa.begin_enrolment(user, label=payload.label, request=request_ctx)
    return MfaEnrolmentResponse(
        method_id=str(challenge.method_id),
        secret=challenge.secret,
        provisioning_uri=challenge.provisioning_uri,
        recovery_codes=challenge.recovery_codes,
    )


@router.post(
    "/confirm",
    response_model=MfaStatusResponse,
    summary="Confirm TOTP enrolment",
    description="Activates the pending method. From this point the account requires MFA to sign in.",
    dependencies=[AuthRateLimit],
)
async def confirm_enrolment(
    payload: MfaCodeRequest,
    user: CurrentUser,
    mfa: MfaServiceDep,
    settings: SettingsDep,
    request_ctx: RequestCtx,
) -> MfaStatusResponse:
    await mfa.confirm_enrolment(user, payload.code, request=request_ctx)
    state = await mfa.status(user)
    state["required"] = state["required"] or mfa_is_required(user, settings)
    return MfaStatusResponse.model_validate(state)


@router.post(
    "/verify",
    response_model=MessageResponse,
    summary="Verify a code",
    description=(
        "Step-up verification for an already-authenticated session. Accepts either a TOTP "
        "code or a recovery code; a recovery code is consumed on use."
    ),
    dependencies=[AuthRateLimit],
)
async def verify_code(
    payload: MfaCodeRequest,
    user: CurrentUser,
    mfa: MfaServiceDep,
    request_ctx: RequestCtx,
) -> MessageResponse:
    if not await mfa.verify(user, payload.code, request=request_ctx):
        raise MfaInvalidError()
    return MessageResponse(message="Code accepted")


@router.post(
    "/recovery-codes",
    response_model=list[str],
    summary="Regenerate recovery codes",
    description=(
        "Issues a fresh set and **invalidates every previously issued code**. Requires a "
        "current TOTP code, so a stolen session cannot silently mint new bypass credentials."
    ),
    dependencies=[AuthRateLimit],
)
async def regenerate_recovery_codes(
    payload: MfaCodeRequest,
    user: CurrentUser,
    mfa: MfaServiceDep,
    request_ctx: RequestCtx,
) -> list[str]:
    if not await mfa.verify(user, payload.code, request=request_ctx):
        raise MfaInvalidError()
    return await mfa.regenerate_recovery_codes(user, request=request_ctx)


@router.post(
    "/disable",
    response_model=MessageResponse,
    summary="Disable your own MFA",
    description="Requires a valid current code. Always audited — this weakens the account.",
    dependencies=[AuthRateLimit],
)
async def disable_own_mfa(
    payload: MfaCodeRequest,
    user: CurrentUser,
    mfa: MfaServiceDep,
    request_ctx: RequestCtx,
) -> MessageResponse:
    if not await mfa.verify(user, payload.code, request=request_ctx):
        raise MfaInvalidError()
    await mfa.disable(user, actor=user, request=request_ctx)
    return MessageResponse(
        message="Multi-factor authentication disabled",
        detail="Your account is now protected by a password alone.",
    )


@router.delete(
    "/users/{user_id}",
    response_model=MessageResponse,
    summary="Reset another user's MFA",
    description=(
        "Administrative recovery for a user who has lost their authenticator **and** their "
        "recovery codes. Recorded in the audit trail against the administrator who performed it."
    ),
)
async def reset_user_mfa(
    user_id: uuid.UUID,
    session: DbSession,
    mfa: MfaServiceDep,
    request_ctx: RequestCtx,
    actor: Annotated[Any, Depends(require(Permission.USER_WRITE))],
) -> MessageResponse:
    target = await session.get(User, user_id)
    if target is None:
        raise NotFoundError("User", user_id)
    await mfa.disable(target, actor=actor, request=request_ctx)
    return MessageResponse(
        message=f"MFA reset for {target.username}",
        detail="They must enrol a new authenticator before signing in if policy requires one.",
    )
