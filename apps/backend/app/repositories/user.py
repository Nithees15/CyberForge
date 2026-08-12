# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Repositories for identity models."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import selectinload

from app.db.base import utcnow
from app.models.user import ApiKey, RefreshToken, User
from app.repositories.base import BaseRepository, rowcount


class UserRepository(BaseRepository[User]):
    model = User
    searchable_fields = ("username", "email", "full_name")
    sortable_fields = ("username", "email", "role", "created_at", "updated_at", "last_login_at")
    default_sort = "username"
    #: Fields that may legitimately be set back to NULL by an update.
    nullable_updates = ("full_name", "avatar_url", "bio", "locked_until")

    async def get_by_email(self, email: str, *, include_deleted: bool = False) -> User | None:
        """Case-insensitive email lookup.

        Emails are normalised to lowercase on write, but the comparison is done
        case-insensitively as well so a legacy or externally-created row cannot
        produce a duplicate account.
        """
        statement = self._base_select(include_deleted=include_deleted).where(
            sa.func.lower(User.email) == email.strip().lower()
        )
        result = await self.session.execute(statement.limit(1))
        return result.unique().scalar_one_or_none()

    async def get_by_username(self, username: str, *, include_deleted: bool = False) -> User | None:
        statement = self._base_select(include_deleted=include_deleted).where(
            sa.func.lower(User.username) == username.strip().lower()
        )
        result = await self.session.execute(statement.limit(1))
        return result.unique().scalar_one_or_none()

    async def get_by_identifier(self, identifier: str) -> User | None:
        """Resolve a login identifier that may be either a username or an email."""
        normalized = identifier.strip().lower()
        statement = self._base_select().where(
            sa.or_(
                sa.func.lower(User.username) == normalized,
                sa.func.lower(User.email) == normalized,
            )
        )
        result = await self.session.execute(statement.limit(1))
        return result.unique().scalar_one_or_none()

    async def count_by_role(self) -> dict[str, int]:
        statement = (
            sa.select(User.role, sa.func.count())
            .where(User.deleted_at.is_(None))
            .group_by(User.role)
        )
        result = await self.session.execute(statement)
        return {str(role): int(count) for role, count in result.all()}

    async def count_active(self) -> int:
        return await self.count(is_active=True)

    async def has_any_user(self) -> bool:
        """Used by the bootstrap routine to decide whether to seed an admin."""
        result = await self.session.execute(sa.select(sa.literal(1)).select_from(User).limit(1))
        return result.first() is not None

    async def register_failed_login(self, user: User, *, threshold: int, lock_minutes: int) -> User:
        """Increment the failure counter and lock the account past the threshold."""
        user.failed_login_count += 1
        if user.failed_login_count >= threshold:
            user.locked_until = utcnow() + timedelta(minutes=lock_minutes)
        await self.session.flush()
        return user

    async def touch_last_seen(self, user_id: uuid.UUID) -> None:
        """Update ``last_seen_at`` without loading the row."""
        await self.session.execute(
            sa.update(User).where(User.id == user_id).values(last_seen_at=utcnow())
        )


class RefreshTokenRepository(BaseRepository[RefreshToken]):
    model = RefreshToken
    sortable_fields = ("created_at", "expires_at")
    default_sort = "-created_at"

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        """Look up a token by digest, eager-loading its owner.

        ``selectinload`` is required: callers read ``token.user`` while handling
        the request, and a lazy load under asyncio raises ``MissingGreenlet``
        rather than silently emitting a query.
        """
        statement = (
            sa.select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .options(selectinload(RefreshToken.user))
            .limit(1)
        )
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()

    async def list_active_for_user(self, user_id: uuid.UUID) -> list[RefreshToken]:
        statement = sa.select(RefreshToken).where(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.used_at.is_(None),
            RefreshToken.expires_at > utcnow(),
        )
        result = await self.session.execute(statement)
        return list(result.unique().scalars().all())

    async def revoke_family(self, family_id: uuid.UUID, *, reason: str) -> int:
        """Revoke every unrevoked token in a family (theft response, ADR-0005)."""
        result = await self.session.execute(
            sa.update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=utcnow(), revoked_reason=reason)
        )
        return rowcount(result)

    async def revoke_all_for_user(self, user_id: uuid.UUID, *, reason: str) -> int:
        result = await self.session.execute(
            sa.update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=utcnow(), revoked_reason=reason)
        )
        return rowcount(result)

    async def purge_expired(self, *, older_than: datetime | None = None) -> int:
        """Hard-delete tokens past their usefulness.

        Refresh tokens are hard-deleted by design (ADR-0016) — a revoked token
        that still exists is an unnecessary liability.
        """
        cutoff = older_than or utcnow()
        result = await self.session.execute(
            sa.delete(RefreshToken).where(RefreshToken.expires_at < cutoff)
        )
        return rowcount(result)


class ApiKeyRepository(BaseRepository[ApiKey]):
    model = ApiKey
    searchable_fields = ("name", "prefix")
    sortable_fields = ("name", "created_at", "last_used_at")
    default_sort = "-created_at"

    async def get_by_hash(self, key_hash: str) -> ApiKey | None:
        statement = sa.select(ApiKey).where(ApiKey.key_hash == key_hash).limit(1)
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()

    async def get_by_prefix(self, prefix: str) -> ApiKey | None:
        statement = sa.select(ApiKey).where(ApiKey.prefix == prefix).limit(1)
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()

    async def list_for_user(self, user_id: uuid.UUID) -> list[ApiKey]:
        return await self.list_all(user_id=user_id)
