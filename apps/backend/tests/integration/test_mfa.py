# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Multi-factor authentication.

The properties worth pinning are the ones that make MFA meaningful rather than
decorative: an unconfirmed method must not satisfy a challenge, a code must not
work twice, and recovery codes must be single-use.
"""

from __future__ import annotations

import pyotp
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.permissions import Role
from app.models.user import User
from app.services.mfa_service import MfaService, mfa_is_required

pytestmark = pytest.mark.asyncio


async def _enrol(session: AsyncSession, user: User) -> tuple[MfaService, str, list[str]]:
    """Complete a full enrolment and return the service, secret and codes."""
    service = MfaService(session)
    challenge = await service.begin_enrolment(user)
    code = pyotp.TOTP(challenge.secret).now()
    await service.confirm_enrolment(user, code)
    return service, challenge.secret, challenge.recovery_codes


async def test_enrolment_is_two_phase(session: AsyncSession, admin_user: User) -> None:
    service = MfaService(session)
    challenge = await service.begin_enrolment(admin_user)

    status = await service.status(admin_user)
    assert status["enabled"] is False, "an unconfirmed method must not count as enabled"
    assert status["enrolment_pending"] is True

    await service.confirm_enrolment(admin_user, pyotp.TOTP(challenge.secret).now())
    assert (await service.status(admin_user))["enabled"] is True


async def test_unconfirmed_method_cannot_satisfy_a_challenge(
    session: AsyncSession, admin_user: User
) -> None:
    """Otherwise merely *starting* enrolment would weaken the account."""
    service = MfaService(session)
    challenge = await service.begin_enrolment(admin_user)

    assert await service.verify(admin_user, pyotp.TOTP(challenge.secret).now()) is False


async def test_confirmation_rejects_a_wrong_code(session: AsyncSession, admin_user: User) -> None:
    service = MfaService(session)
    await service.begin_enrolment(admin_user)

    with pytest.raises(BadRequestError):
        await service.confirm_enrolment(admin_user, "000000")


async def test_confirm_without_enrolment_is_not_found(
    session: AsyncSession, admin_user: User
) -> None:
    with pytest.raises(NotFoundError):
        await MfaService(session).confirm_enrolment(admin_user, "123456")


async def test_valid_code_is_accepted(session: AsyncSession, admin_user: User) -> None:
    service, secret, _ = await _enrol(session, admin_user)
    assert await service.verify(admin_user, pyotp.TOTP(secret).now()) is True


async def test_a_code_cannot_be_replayed(session: AsyncSession, admin_user: User) -> None:
    """A TOTP code is valid for a whole 30-second step, so the same code works
    twice unless the last accepted counter is recorded and re-use rejected."""
    service, secret, _ = await _enrol(session, admin_user)
    code = pyotp.TOTP(secret).now()

    assert await service.verify(admin_user, code) is True
    assert await service.verify(admin_user, code) is False


async def test_wrong_code_is_rejected(session: AsyncSession, admin_user: User) -> None:
    service, secret, _ = await _enrol(session, admin_user)
    wrong = "000000" if pyotp.TOTP(secret).now() != "000000" else "111111"
    assert await service.verify(admin_user, wrong) is False


async def test_recovery_code_works_once(session: AsyncSession, admin_user: User) -> None:
    service, _, codes = await _enrol(session, admin_user)

    assert await service.verify(admin_user, codes[0]) is True
    assert await service.verify(admin_user, codes[0]) is False, "recovery codes are single-use"
    assert await service.count_unused_recovery_codes(admin_user) == len(codes) - 1


async def test_recovery_codes_are_not_stored_in_the_clear(
    session: AsyncSession, admin_user: User
) -> None:
    import sqlalchemy as sa

    from app.models.identity import RecoveryCode

    _, _, codes = await _enrol(session, admin_user)
    stored = (await session.execute(sa.select(RecoveryCode.code_hash))).scalars().all()

    assert codes[0] not in stored
    assert all(len(digest) == 64 for digest in stored), "expected SHA-256 hex digests"


async def test_regenerating_invalidates_the_previous_set(
    session: AsyncSession, admin_user: User
) -> None:
    service, _, old_codes = await _enrol(session, admin_user)
    new_codes = await service.regenerate_recovery_codes(admin_user)

    assert set(old_codes).isdisjoint(new_codes)
    assert await service.verify(admin_user, old_codes[0]) is False
    assert await service.verify(admin_user, new_codes[0]) is True


async def test_totp_secret_is_encrypted_at_rest(session: AsyncSession, admin_user: User) -> None:
    import sqlalchemy as sa

    from app.models.identity import MfaMethod

    _, secret, _ = await _enrol(session, admin_user)
    stored = (await session.execute(sa.select(MfaMethod.secret_encrypted))).scalar_one()

    assert secret not in stored
    assert stored.startswith("v1:")


async def test_re_enrolling_a_confirmed_method_is_a_conflict(
    session: AsyncSession, admin_user: User
) -> None:
    service, _, _ = await _enrol(session, admin_user)
    with pytest.raises(ConflictError):
        await service.begin_enrolment(admin_user)


async def test_restarting_an_abandoned_enrolment_is_allowed(
    session: AsyncSession, admin_user: User
) -> None:
    """A user who mis-scans the QR code must be able to start over."""
    service = MfaService(session)
    first = await service.begin_enrolment(admin_user)
    second = await service.begin_enrolment(admin_user)

    assert first.secret != second.secret
    await service.confirm_enrolment(admin_user, pyotp.TOTP(second.secret).now())


async def test_disable_removes_everything(session: AsyncSession, admin_user: User) -> None:
    service, _secret, codes = await _enrol(session, admin_user)
    await service.disable(admin_user, actor=admin_user)

    status = await service.status(admin_user)
    assert status["enabled"] is False
    assert status["recovery_codes_remaining"] == 0
    assert await service.verify(admin_user, codes[1]) is False
    assert admin_user.mfa_required is False


async def test_lockout_after_repeated_failures(session: AsyncSession, admin_user: User) -> None:
    from app.services.mfa_service import MAX_MFA_ATTEMPTS

    service, secret, _ = await _enrol(session, admin_user)
    for _ in range(MAX_MFA_ATTEMPTS):
        await service.verify(admin_user, "000000")

    # Even a genuine code is refused once the method is locked.
    assert await service.verify(admin_user, pyotp.TOTP(secret).now()) is False


# ------------------------------------------------------------------- policy


async def test_policy_off_by_default(session: AsyncSession, student_user: User, settings) -> None:
    assert mfa_is_required(student_user, settings) is False


async def test_enrolled_user_always_requires_mfa(
    session: AsyncSession, admin_user: User, settings
) -> None:
    await _enrol(session, admin_user)
    assert mfa_is_required(admin_user, settings) is True


async def test_admin_enforcement_applies_to_administrators_only(
    session: AsyncSession, admin_user: User, student_user: User, settings
) -> None:
    original = settings.mfa_enforce_for_admins
    settings.mfa_enforce_for_admins = True
    try:
        assert mfa_is_required(admin_user, settings) is True
        assert mfa_is_required(student_user, settings) is False
    finally:
        settings.mfa_enforce_for_admins = original


async def test_break_glass_accounts_are_exempt(
    session: AsyncSession, admin_user: User, settings
) -> None:
    """A misconfigured IdP or a lost authenticator must not lock every operator
    out — that is what break-glass accounts exist for (their use is audited)."""
    original = settings.mfa_required_globally
    settings.mfa_required_globally = True
    admin_user.is_break_glass = True
    try:
        assert mfa_is_required(admin_user, settings) is False
    finally:
        settings.mfa_required_globally = original
        admin_user.is_break_glass = False


async def test_global_enforcement_covers_every_role(
    session: AsyncSession, student_user: User, settings
) -> None:
    original = settings.mfa_required_globally
    settings.mfa_required_globally = True
    try:
        assert mfa_is_required(student_user, settings) is True
    finally:
        settings.mfa_required_globally = original


async def test_guest_role_is_unaffected_by_admin_enforcement(
    session: AsyncSession, settings
) -> None:
    guest = User(
        email="guest@test.local",
        username="guest",
        hashed_password="x",
        role=Role.GUEST.value,
    )
    original = settings.mfa_enforce_for_admins
    settings.mfa_enforce_for_admins = True
    try:
        assert mfa_is_required(guest, settings) is False
    finally:
        settings.mfa_enforce_for_admins = original
