# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""User administration."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AlreadyExistsError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.pagination import Page, PageParams
from app.core.permissions import Role
from app.core.security import generate_api_key, hash_password
from app.db.base import utcnow
from app.models.enums import AuditAction
from app.models.user import ApiKey, User
from app.repositories.lab import LabRepository
from app.repositories.user import ApiKeyRepository, RefreshTokenRepository, UserRepository
from app.schemas.user import ApiKeyCreate, UserCreate, UserProfileUpdate, UserUpdate
from app.services.audit_service import AuditService, RequestContext


class UserService:
    """CRUD and role management for accounts."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.repo = UserRepository(session)
        self.tokens = RefreshTokenRepository(session)
        self.api_keys = ApiKeyRepository(session)
        self.labs = LabRepository(session)
        self.audit = AuditService(session)

    # ------------------------------------------------------------------ read
    async def get(self, user_id: uuid.UUID, *, include_deleted: bool = False) -> User:
        user = await self.repo.get(user_id, include_deleted=include_deleted)
        if user is None:
            raise NotFoundError("User", user_id)
        return user

    async def list_users(
        self,
        params: PageParams,
        *,
        role: str | None = None,
        is_active: bool | None = None,
        include_deleted: bool = False,
    ) -> Page[User]:
        return await self.repo.paginate(
            params, include_deleted=include_deleted, role=role, is_active=is_active
        )

    async def stats(self) -> dict[str, Any]:
        by_role = await self.repo.count_by_role()
        total = await self.repo.count()
        active = await self.repo.count(is_active=True)
        all_users = await self.repo.list_all()
        locked = sum(1 for user in all_users if user.is_locked)
        cutoff = utcnow() - timedelta(days=30)
        recent = sum(1 for user in all_users if user.created_at >= cutoff)
        return {
            "total": total,
            "active": active,
            "inactive": total - active,
            "locked": locked,
            "by_role": {role.value: by_role.get(role.value, 0) for role in Role},
            "created_last_30_days": recent,
        }

    async def detail(self, user: User) -> dict[str, Any]:
        """Assemble the administrator detail view."""
        lab_count = await self.labs.count(owner_id=user.id)
        sessions = await self.tokens.list_active_for_user(user.id)
        return {
            "lab_count": lab_count,
            "active_session_count": len({token.family_id for token in sessions}),
            "is_locked": user.is_locked,
            "permissions": sorted(p.value for p in user.permissions),
        }

    # ----------------------------------------------------------------- write
    async def create(
        self, payload: UserCreate, *, actor: User, request: RequestContext | None = None
    ) -> User:
        if await self.repo.get_by_email(payload.email, include_deleted=True):
            raise AlreadyExistsError("User", "email", payload.email)
        if await self.repo.get_by_username(payload.username, include_deleted=True):
            raise AlreadyExistsError("User", "username", payload.username)

        self._guard_privilege_escalation(actor, payload.role, is_superuser=payload.is_superuser)

        user = User(
            email=payload.email,
            username=payload.username,
            full_name=payload.full_name,
            bio=payload.bio,
            hashed_password=hash_password(payload.password),
            role=payload.role.value,
            is_active=payload.is_active,
            is_superuser=payload.is_superuser,
            is_verified=True,  # administrator-created accounts are pre-verified
            password_changed_at=utcnow(),
        )
        self.session.add(user)
        await self.session.flush()

        await self.audit.record(
            AuditAction.USER_CREATED,
            actor=actor,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message=f"Created user '{user.username}' with role '{user.role}'",
            request=request,
        )
        return user

    async def update(
        self,
        user: User,
        payload: UserUpdate,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> User:
        data = payload.model_dump(exclude_unset=True)

        if "email" in data and data["email"] != user.email:
            existing = await self.repo.get_by_email(data["email"], include_deleted=True)
            if existing is not None and existing.id != user.id:
                raise AlreadyExistsError("User", "email", data["email"])
        if "username" in data and data["username"] != user.username:
            existing = await self.repo.get_by_username(data["username"], include_deleted=True)
            if existing is not None and existing.id != user.id:
                raise AlreadyExistsError("User", "username", data["username"])

        new_role = data.get("role")
        # Run the escalation guard whenever *either* lever is touched. Gating it
        # on `role` alone let `{"is_superuser": true}` through untouched, which
        # is a direct privilege escalation for anyone holding `user:write`.
        if new_role is not None or "is_superuser" in data:
            self._guard_privilege_escalation(
                actor, new_role or user.role, is_superuser=data.get("is_superuser")
            )
        if new_role is not None:
            await self._guard_last_administrator(user, new_role)

        # An administrator must not be able to lock themselves out.
        if user.id == actor.id:
            if data.get("is_active") is False:
                raise ConflictError("You cannot deactivate your own account")
            if data.get("is_superuser") is False and actor.is_superuser:
                raise ConflictError("You cannot remove your own superuser status")

        previous_role = user.role
        for field, value in data.items():
            setattr(user, field, value.value if hasattr(value, "value") else value)
        await self.session.flush()

        if new_role is not None and previous_role != user.role:
            await self.audit.record(
                AuditAction.USER_ROLE_CHANGED,
                actor=actor,
                resource_type="user",
                resource_id=user.id,
                resource_label=user.username,
                message=f"Role changed from '{previous_role}' to '{user.role}'",
                context={"from": previous_role, "to": user.role},
                request=request,
            )
            # A role change alters effective permissions, but existing access
            # tokens carry the old scopes until they expire. Revoking refresh
            # tokens bounds that window to one access-token lifetime.
            await self.tokens.revoke_all_for_user(user.id, reason="role_changed")

        await self.audit.record(
            AuditAction.USER_UPDATED,
            actor=actor,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message=f"Updated fields: {', '.join(sorted(data))}",
            request=request,
        )
        return user

    async def update_profile(self, user: User, payload: UserProfileUpdate) -> User:
        """Self-service profile update — cannot touch role or activation."""
        data = payload.model_dump(exclude_unset=True)
        for field, value in data.items():
            setattr(user, field, value)
        await self.session.flush()
        return user

    async def delete(
        self, user: User, *, actor: User, hard: bool = False, request: RequestContext | None = None
    ) -> None:
        if user.id == actor.id:
            raise ConflictError("You cannot delete your own account")
        await self._guard_last_administrator(user, None)

        lab_count = await self.labs.count(owner_id=user.id)
        if lab_count and hard:
            raise ConflictError(
                f"'{user.username}' still owns {lab_count} lab(s). Reassign or delete them first, "
                "or use a soft delete."
            )

        await self.tokens.revoke_all_for_user(user.id, reason="user_deleted")
        await self.repo.delete(user, hard=hard)

        await self.audit.record(
            AuditAction.USER_DELETED,
            actor=actor,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message=f"{'Permanently deleted' if hard else 'Soft-deleted'} user '{user.username}'",
            request=request,
        )

    async def restore(
        self, user: User, *, actor: User, request: RequestContext | None = None
    ) -> User:
        await self.repo.restore(user)
        await self.audit.record(
            AuditAction.USER_UPDATED,
            actor=actor,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message="Restored soft-deleted user",
            request=request,
        )
        return user

    async def unlock(
        self, user: User, *, actor: User, request: RequestContext | None = None
    ) -> User:
        user.failed_login_count = 0
        user.locked_until = None
        await self.session.flush()
        await self.audit.record(
            AuditAction.USER_UPDATED,
            actor=actor,
            resource_type="user",
            resource_id=user.id,
            resource_label=user.username,
            message="Account unlocked",
            request=request,
        )
        return user

    # ------------------------------------------------------------- api keys
    async def create_api_key(self, user: User, payload: ApiKeyCreate) -> tuple[ApiKey, str]:
        """Create an API key, returning the row and the one-time secret."""
        full_key, prefix, digest = generate_api_key()
        expires_at = (
            utcnow() + timedelta(days=payload.expires_in_days) if payload.expires_in_days else None
        )
        api_key = ApiKey(
            user_id=user.id,
            name=payload.name,
            prefix=prefix,
            key_hash=digest,
            scopes=payload.scopes,
            expires_at=expires_at,
        )
        self.session.add(api_key)
        await self.session.flush()
        return api_key, full_key

    async def revoke_api_key(self, user: User, key_id: uuid.UUID) -> ApiKey:
        api_key = await self.api_keys.get(key_id)
        if api_key is None or api_key.user_id != user.id:
            raise NotFoundError("API key", key_id)
        api_key.revoked_at = utcnow()
        await self.session.flush()
        return api_key

    # -------------------------------------------------------------- guards
    @staticmethod
    def _guard_privilege_escalation(
        actor: User, target_role: Role | str, *, is_superuser: bool | None = None
    ) -> None:
        """Prevent an actor from granting privileges they do not hold.

        Without this, an instructor with ``user:write`` could promote themselves
        (or anyone) to administrator, which would make the whole RBAC model
        decorative.
        """
        if actor.is_superuser:
            return
        if is_superuser:
            raise PermissionDeniedError("Only a superuser can grant superuser status")

        role_value = target_role.value if isinstance(target_role, Role) else str(target_role)
        if role_value == Role.ADMINISTRATOR.value and actor.role != Role.ADMINISTRATOR.value:
            raise PermissionDeniedError("Only an administrator can assign the administrator role")

    async def _guard_last_administrator(self, user: User, new_role: Role | str | None) -> None:
        """Refuse to remove the final administrator, which would orphan the install."""
        was_admin = user.role == Role.ADMINISTRATOR.value or user.is_superuser
        if not was_admin:
            return
        new_value = (
            new_role.value if isinstance(new_role, Role) else (str(new_role) if new_role else None)
        )
        if new_value == Role.ADMINISTRATOR.value:
            return

        counts = await self.repo.count_by_role()
        if counts.get(Role.ADMINISTRATOR.value, 0) <= 1:
            raise ConflictError(
                "This is the only administrator account. Promote another user before "
                "changing or removing it."
            )
