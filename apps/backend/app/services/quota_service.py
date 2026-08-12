# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Resource quotas and custom-role resolution.

Quotas resolve in a deliberate order — **user → team → global** — so a specific
grant always beats a general one, and a team ceiling can be relaxed for one
person without editing the team.

A quota of ``0`` means unlimited. Using ``None`` for "inherit" and ``0`` for
"unlimited" keeps the two genuinely different states distinguishable, which a
single nullable integer could not do.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.permissions import Permission, permissions_for
from app.db.base import utcnow
from app.models.identity import CustomRole, Team, TeamMember, UserRoleAssignment
from app.models.lab import Lab
from app.models.storage import StorageObject
from app.models.user import User

logger = get_logger(__name__)


class QuotaExceededError(AppError):
    """A resource ceiling would be breached."""

    status_code = 409
    code = "quota_exceeded"
    title = "Resource quota exceeded"

    def __init__(self, resource: str, used: int, limit: int, scope: str) -> None:
        super().__init__(
            f"{scope} quota for {resource} exceeded: {used} of {limit} in use.",
            extra={"resource": resource, "used": used, "limit": limit, "scope": scope},
        )


@dataclass(frozen=True, slots=True)
class ResolvedQuota:
    """Effective limits for one user, with the scope each came from."""

    max_labs: int
    max_running_labs: int
    max_memory_mb: int
    max_storage_mb: int
    source: dict[str, str]

    def is_unlimited(self, field: str) -> bool:
        return bool(getattr(self, field) == 0)


@dataclass(frozen=True, slots=True)
class QuotaUsage:
    labs: int
    running_labs: int
    memory_mb: int
    storage_mb: int


class QuotaService:
    """Resolves and enforces quotas; resolves custom roles."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()

    # ------------------------------------------------------------- resolution
    async def resolve(self, user: User) -> ResolvedQuota:
        """Resolve effective limits: user → team → global."""
        team = await self._primary_team(user)
        source: dict[str, str] = {}

        def pick(
            field: str, user_value: int | None, team_value: int | None, global_value: int
        ) -> int:
            if user_value is not None:
                source[field] = "user"
                return user_value
            if team_value is not None:
                source[field] = f"team:{team.slug}" if team else "team"
                return team_value
            source[field] = "global"
            return global_value

        return ResolvedQuota(
            max_labs=pick(
                "max_labs",
                user.max_labs,
                team.max_labs if team else None,
                self.settings.quota_max_labs_per_user,
            ),
            max_running_labs=pick(
                "max_running_labs",
                user.max_running_labs,
                team.max_running_labs if team else None,
                self.settings.quota_max_running_labs_per_user,
            ),
            max_memory_mb=pick(
                "max_memory_mb",
                user.max_memory_mb,
                team.max_memory_mb if team else None,
                self.settings.quota_max_memory_mb_per_user,
            ),
            max_storage_mb=pick(
                "max_storage_mb",
                None,
                team.max_storage_mb if team else None,
                self.settings.quota_max_storage_mb_per_user,
            ),
            source=source,
        )

    async def _primary_team(self, user: User) -> Team | None:
        """A user's first team. Multi-team users resolve against one team.

        Picking the *most permissive* team would let anyone raise their own
        ceiling by joining a generous team, so the first (oldest) membership
        wins instead — predictable, and not gameable.
        """
        result = await self.session.execute(
            sa.select(Team)
            .join(TeamMember, TeamMember.team_id == Team.id)
            .where(TeamMember.user_id == user.id, Team.deleted_at.is_(None))
            .order_by(TeamMember.created_at)
            .limit(1)
        )
        return result.unique().scalar_one_or_none()

    # ------------------------------------------------------------------ usage
    async def usage(self, user: User) -> QuotaUsage:
        labs = await self.session.execute(
            sa.select(sa.func.count())
            .select_from(Lab)
            .where(Lab.owner_id == user.id, Lab.deleted_at.is_(None))
        )
        running = await self.session.execute(
            sa.select(sa.func.count())
            .select_from(Lab)
            .where(
                Lab.owner_id == user.id,
                Lab.deleted_at.is_(None),
                Lab.status.in_(["running", "sleeping", "provisioning"]),
            )
        )
        memory = await self.session.execute(
            sa.select(sa.func.coalesce(sa.func.sum(Lab.memory_limit_mb), 0)).where(
                Lab.owner_id == user.id,
                Lab.deleted_at.is_(None),
                Lab.status.in_(["running", "sleeping", "provisioning"]),
            )
        )
        storage = await self.session.execute(
            sa.select(sa.func.coalesce(sa.func.sum(StorageObject.size_bytes), 0)).where(
                StorageObject.owner_id == user.id, StorageObject.deleted_at.is_(None)
            )
        )
        return QuotaUsage(
            labs=int(labs.scalar_one()),
            running_labs=int(running.scalar_one()),
            memory_mb=int(memory.scalar_one() or 0),
            storage_mb=int(storage.scalar_one()) // (1024 * 1024),
        )

    # ------------------------------------------------------------ enforcement
    async def check_can_create_lab(self, user: User) -> None:
        quota = await self.resolve(user)
        if quota.max_labs == 0:
            return
        usage = await self.usage(user)
        if usage.labs >= quota.max_labs:
            raise QuotaExceededError("labs", usage.labs, quota.max_labs, quota.source["max_labs"])

    async def check_can_start_lab(self, user: User, lab: Lab) -> None:
        """Check running-lab and memory ceilings before provisioning."""
        quota = await self.resolve(user)
        usage = await self.usage(user)

        if quota.max_running_labs and usage.running_labs >= quota.max_running_labs:
            raise QuotaExceededError(
                "running labs",
                usage.running_labs,
                quota.max_running_labs,
                quota.source["max_running_labs"],
            )

        if quota.max_memory_mb:
            requested = lab.memory_limit_mb or sum(
                service.memory_limit_mb or 0 for service in lab.services
            )
            if usage.memory_mb + requested > quota.max_memory_mb:
                raise QuotaExceededError(
                    "memory (MB)",
                    usage.memory_mb + requested,
                    quota.max_memory_mb,
                    quota.source["max_memory_mb"],
                )

    async def check_can_store(self, user: User, additional_bytes: int) -> None:
        quota = await self.resolve(user)
        if quota.max_storage_mb == 0:
            return
        usage = await self.usage(user)
        projected = usage.storage_mb + additional_bytes // (1024 * 1024)
        if projected > quota.max_storage_mb:
            raise QuotaExceededError(
                "storage (MB)", projected, quota.max_storage_mb, quota.source["max_storage_mb"]
            )

    # ------------------------------------------------------------ custom roles
    async def effective_permissions(self, user: User) -> frozenset[Permission]:
        """Built-in role grants, unioned with any active custom roles.

        Custom roles can only *add*. A subtractive model would make it possible
        to silently strip an administrator's access through a role assignment,
        which is a privilege-escalation risk in the other direction.
        """
        if user.is_superuser:
            return frozenset(Permission)

        granted = set(permissions_for(user.role))

        result = await self.session.execute(
            sa.select(CustomRole)
            .join(UserRoleAssignment, UserRoleAssignment.role_id == CustomRole.id)
            .where(
                UserRoleAssignment.user_id == user.id,
                CustomRole.deleted_at.is_(None),
                sa.or_(
                    UserRoleAssignment.expires_at.is_(None),
                    UserRoleAssignment.expires_at > utcnow(),
                ),
            )
        )
        for role in result.unique().scalars().all():
            if role.inherits_role:
                granted |= set(permissions_for(role.inherits_role))
            for name in role.permissions:
                try:
                    granted.add(Permission(name))
                except ValueError:
                    # A permission removed from the code must not break sign-in
                    # for a user still holding it.
                    logger.debug(
                        "unknown_permission_in_custom_role", role=role.slug, permission=name
                    )
        return frozenset(granted)

    async def grant_role(
        self,
        user: User,
        role_id: uuid.UUID,
        *,
        granted_by: User,
        expires_at: object | None = None,
        reason: str | None = None,
    ) -> UserRoleAssignment:
        assignment = UserRoleAssignment(
            user_id=user.id,
            role_id=role_id,
            granted_by_id=granted_by.id,
            reason=reason,
        )
        if expires_at is not None:
            assignment.expires_at = expires_at  # type: ignore[assignment]
        await self.session.merge(assignment)
        await self.session.flush()
        return assignment

    async def revoke_role(self, user: User, role_id: uuid.UUID) -> None:
        await self.session.execute(
            sa.delete(UserRoleAssignment).where(
                UserRoleAssignment.user_id == user.id, UserRoleAssignment.role_id == role_id
            )
        )

    async def purge_expired_assignments(self) -> int:
        result = await self.session.execute(
            sa.delete(UserRoleAssignment).where(
                UserRoleAssignment.expires_at.is_not(None),
                UserRoleAssignment.expires_at < utcnow(),
            )
        )
        return int(getattr(result, "rowcount", 0) or 0)
