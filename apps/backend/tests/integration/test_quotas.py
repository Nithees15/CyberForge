# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Quota resolution and enforcement.

The resolution order (user → team → global) and the meaning of ``0`` are the
two things a mistake here would get wrong in a way that is hard to notice: a
limit that silently stops applying, or a limit of zero read as "none allowed"
instead of "unlimited".
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import Permission
from app.models.enums import LabStatus
from app.models.identity import CustomRole, Team, TeamMember, UserRoleAssignment
from app.models.lab import Lab
from app.models.user import User
from app.services.quota_service import QuotaExceededError, QuotaService

pytestmark = pytest.mark.asyncio


async def _make_lab(session: AsyncSession, owner: User, *, status: str, memory: int = 512) -> Lab:
    lab = Lab(
        slug=f"lab-{owner.username}-{status}-{memory}",
        name="Lab",
        status=status,
        owner_id=owner.id,
        memory_limit_mb=memory,
    )
    session.add(lab)
    await session.flush()
    return lab


async def _join_team(session: AsyncSession, user: User, team: Team) -> None:
    session.add(TeamMember(team_id=team.id, user_id=user.id))
    await session.flush()


# ---------------------------------------------------------------- resolution


async def test_global_defaults_apply_when_nothing_is_set(
    session: AsyncSession, student_user: User, settings
) -> None:
    quota = await QuotaService(session, settings).resolve(student_user)

    assert quota.max_labs == settings.quota_max_labs_per_user
    assert quota.source["max_labs"] == "global"


async def test_team_quota_overrides_the_global_default(
    session: AsyncSession, student_user: User, settings
) -> None:
    team = Team(slug="blue", name="Blue Team", max_labs=7)
    session.add(team)
    await session.flush()
    await _join_team(session, student_user, team)

    quota = await QuotaService(session, settings).resolve(student_user)

    assert quota.max_labs == 7
    assert quota.source["max_labs"] == "team:blue"


async def test_user_override_beats_the_team_quota(
    session: AsyncSession, student_user: User, settings
) -> None:
    team = Team(slug="blue", name="Blue Team", max_labs=7)
    session.add(team)
    await session.flush()
    await _join_team(session, student_user, team)
    student_user.max_labs = 2
    await session.flush()

    quota = await QuotaService(session, settings).resolve(student_user)

    assert quota.max_labs == 2
    assert quota.source["max_labs"] == "user"


async def test_unset_fields_still_fall_through_per_field(
    session: AsyncSession, student_user: User, settings
) -> None:
    """Resolution is per field, so a user override of one limit must not pin
    the others to the same scope."""
    team = Team(slug="blue", name="Blue Team", max_labs=7, max_running_labs=3)
    session.add(team)
    await session.flush()
    await _join_team(session, student_user, team)
    student_user.max_labs = 2
    await session.flush()

    quota = await QuotaService(session, settings).resolve(student_user)

    assert quota.source["max_labs"] == "user"
    assert quota.source["max_running_labs"] == "team:blue"


async def test_oldest_membership_wins_for_multi_team_users(
    session: AsyncSession, student_user: User, settings
) -> None:
    """Picking the most permissive team would let anyone raise their own
    ceiling by joining a generous team."""
    first = Team(slug="first", name="First", max_labs=1)
    second = Team(slug="second", name="Second", max_labs=999)
    session.add_all([first, second])
    await session.flush()
    await _join_team(session, student_user, first)
    await _join_team(session, student_user, second)

    quota = await QuotaService(session, settings).resolve(student_user)

    assert quota.max_labs == 1


async def test_zero_means_unlimited(session: AsyncSession, student_user: User, settings) -> None:
    student_user.max_labs = 0
    await session.flush()

    quota = await QuotaService(session, settings).resolve(student_user)
    assert quota.is_unlimited("max_labs") is True


# --------------------------------------------------------------------- usage


async def test_usage_counts_only_the_users_live_labs(
    session: AsyncSession, student_user: User, admin_user: User, settings
) -> None:
    await _make_lab(session, student_user, status=LabStatus.RUNNING.value, memory=512)
    await _make_lab(session, student_user, status=LabStatus.STOPPED.value, memory=256)
    await _make_lab(session, admin_user, status=LabStatus.RUNNING.value, memory=1024)

    usage = await QuotaService(session, settings).usage(student_user)

    assert usage.labs == 2
    assert usage.running_labs == 1
    assert usage.memory_mb == 512, "only running labs consume memory"


# --------------------------------------------------------------- enforcement


async def test_create_is_refused_at_the_ceiling(
    session: AsyncSession, student_user: User, settings
) -> None:
    student_user.max_labs = 1
    await _make_lab(session, student_user, status=LabStatus.DRAFT.value)

    with pytest.raises(QuotaExceededError) as exc:
        await QuotaService(session, settings).check_can_create_lab(student_user)

    assert exc.value.status_code == 409


async def test_create_is_allowed_below_the_ceiling(
    session: AsyncSession, student_user: User, settings
) -> None:
    student_user.max_labs = 5
    await _make_lab(session, student_user, status=LabStatus.DRAFT.value)

    await QuotaService(session, settings).check_can_create_lab(student_user)


async def test_unlimited_quota_never_refuses(
    session: AsyncSession, student_user: User, settings
) -> None:
    student_user.max_labs = 0
    for index in range(3):
        await _make_lab(
            session, student_user, status=LabStatus.DRAFT.value, memory=64 * (index + 1)
        )

    await QuotaService(session, settings).check_can_create_lab(student_user)


async def test_running_lab_ceiling_is_enforced(
    session: AsyncSession, student_user: User, settings
) -> None:
    student_user.max_running_labs = 1
    await _make_lab(session, student_user, status=LabStatus.RUNNING.value)
    candidate = await _make_lab(session, student_user, status=LabStatus.STOPPED.value, memory=128)

    with pytest.raises(QuotaExceededError):
        await QuotaService(session, settings).check_can_start_lab(student_user, candidate)


async def test_memory_ceiling_is_enforced(
    session: AsyncSession, student_user: User, settings
) -> None:
    student_user.max_memory_mb = 1024
    await _make_lab(session, student_user, status=LabStatus.RUNNING.value, memory=768)
    candidate = await _make_lab(session, student_user, status=LabStatus.STOPPED.value, memory=512)

    with pytest.raises(QuotaExceededError):
        await QuotaService(session, settings).check_can_start_lab(student_user, candidate)


# --------------------------------------------------------------- custom roles


async def test_custom_role_adds_permissions(
    session: AsyncSession, student_user: User, settings
) -> None:
    role = CustomRole(
        slug="lab-builder",
        name="Lab Builder",
        permissions=[Permission.LAB_CREATE.value, Permission.LAB_DELETE.value],
    )
    session.add(role)
    await session.flush()
    session.add(UserRoleAssignment(user_id=student_user.id, role_id=role.id))
    await session.flush()

    granted = await QuotaService(session, settings).effective_permissions(student_user)

    assert Permission.LAB_CREATE in granted
    assert Permission.LAB_READ in granted, "the built-in role's grants are kept"


async def test_expired_grants_do_not_apply(
    session: AsyncSession, student_user: User, settings
) -> None:
    from datetime import timedelta

    from app.db.base import utcnow

    role = CustomRole(slug="temp", name="Temporary", permissions=[Permission.USER_DELETE.value])
    session.add(role)
    await session.flush()
    session.add(
        UserRoleAssignment(
            user_id=student_user.id,
            role_id=role.id,
            expires_at=utcnow() - timedelta(hours=1),
        )
    )
    await session.flush()

    granted = await QuotaService(session, settings).effective_permissions(student_user)
    assert Permission.USER_DELETE not in granted


async def test_unknown_permission_strings_are_ignored(
    session: AsyncSession, student_user: User, settings
) -> None:
    """Removing a permission from the code must not break sign-in for a user
    who still holds a role naming it."""
    role = CustomRole(
        slug="stale",
        name="Stale",
        permissions=["lab:create", "permission:that:was:removed"],
    )
    session.add(role)
    await session.flush()
    session.add(UserRoleAssignment(user_id=student_user.id, role_id=role.id))
    await session.flush()

    granted = await QuotaService(session, settings).effective_permissions(student_user)
    assert Permission.LAB_CREATE in granted


async def test_purge_removes_only_expired_assignments(
    session: AsyncSession, student_user: User, admin_user: User, settings
) -> None:
    from datetime import timedelta

    from app.db.base import utcnow

    role = CustomRole(slug="temp", name="Temporary", permissions=[])
    session.add(role)
    await session.flush()
    session.add_all(
        [
            UserRoleAssignment(
                user_id=student_user.id, role_id=role.id, expires_at=utcnow() - timedelta(hours=1)
            ),
            UserRoleAssignment(user_id=admin_user.id, role_id=role.id, expires_at=None),
        ]
    )
    await session.flush()

    assert await QuotaService(session, settings).purge_expired_assignments() == 1
