# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Identity models: users, refresh tokens and API keys."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.permissions import Permission, Role, permissions_for
from app.db.base import (
    Base,
    JSONVariant,
    MetadataMixin,
    SoftDeleteMixin,
    TimestampMixin,
    TimestampTZ,
    UUIDPrimaryKeyMixin,
    utcnow,
)

if TYPE_CHECKING:
    from app.models.identity import MfaMethod, TeamMember
    from app.models.lab import Lab, LabFavorite
    from app.models.notification import Notification


class User(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """A platform account.

    Roles are stored as a string rather than a foreign key to a roles table:
    the role→permission matrix is code (ADR-0007), so a join would add a query
    per request for data that never changes at runtime.
    """

    __tablename__ = "users"
    __table_args__ = (
        sa.Index("ix_users_role_active", "role", "is_active"),
        # `length()` rather than `char_length()` — the former exists on both
        # PostgreSQL and SQLite, keeping the test database portable (ADR-0003).
        sa.CheckConstraint("length(username) >= 3", name="username_min_length"),
    )

    email: Mapped[str] = mapped_column(sa.String(320), nullable=False, unique=True, index=True)
    username: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True, index=True)
    full_name: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)
    hashed_password: Mapped[str] = mapped_column(sa.String(255), nullable=False)

    role: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default=Role.STUDENT.value, server_default=Role.STUDENT.value
    )
    is_active: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true()
    )
    is_superuser: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )
    is_verified: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )

    avatar_url: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    bio: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    #: UI preferences (theme, sidebar state, default page size, ...).
    preferences: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    last_login_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    password_changed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    #: Brute-force protection. Cleared on every successful authentication.
    failed_login_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )
    locked_until: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    # -- enterprise identity -------------------------------------------------
    #: Set when the account originates from an external IdP. A federated user
    #: has no usable local password, so local login must be refused for them.
    idp_slug: Mapped[str | None] = mapped_column(sa.String(64), nullable=True, index=True)
    idp_subject: Mapped[str | None] = mapped_column(sa.String(320), nullable=True, index=True)

    #: Enforced per-user in addition to any role-level policy. Once true, a
    #: password alone never completes authentication.
    mfa_required: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )

    #: Break-glass accounts bypass MFA and SSO enforcement so an operator is
    #: never locked out by a misconfigured IdP. Every use is alerted on.
    is_break_glass: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false(), index=True
    )

    #: Per-user resource ceilings. Null inherits the team, then the global, quota.
    max_labs: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    max_running_labs: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    max_memory_mb: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    # ---------------------------------------------------------- relationships
    refresh_tokens: Mapped[list[RefreshToken]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )
    api_keys: Mapped[list[ApiKey]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="noload"
    )
    labs: Mapped[list[Lab]] = relationship(
        back_populates="owner", foreign_keys="Lab.owner_id", lazy="noload"
    )
    favorites: Mapped[list[LabFavorite]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="noload"
    )
    notifications: Mapped[list[Notification]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="noload"
    )
    mfa_methods: Mapped[list[MfaMethod]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )
    team_memberships: Mapped[list[TeamMember]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )

    # ------------------------------------------------------------- behaviour
    @property
    def role_enum(self) -> Role | None:
        try:
            return Role(self.role)
        except ValueError:
            return None

    @property
    def permissions(self) -> frozenset[Permission]:
        """Effective permissions. ``is_superuser`` short-circuits to everything."""
        if self.is_superuser:
            return frozenset(Permission)
        return permissions_for(self.role)

    def has_permission(self, permission: Permission) -> bool:
        return permission in self.permissions

    @property
    def is_locked(self) -> bool:
        return self.locked_until is not None and self.locked_until > utcnow()

    @property
    def is_federated(self) -> bool:
        """True when the account is owned by an external identity provider."""
        return self.idp_slug is not None

    @property
    def has_confirmed_mfa(self) -> bool:
        """True when at least one second factor is enrolled *and* confirmed.

        An unconfirmed method must never satisfy a challenge — otherwise
        starting enrolment would weaken the account instead of strengthening it.
        """
        return any(method.confirmed_at is not None for method in self.mfa_methods)

    @property
    def display_name(self) -> str:
        return self.full_name or self.username

    def record_successful_login(self) -> None:
        self.last_login_at = utcnow()
        self.last_seen_at = self.last_login_at
        self.failed_login_count = 0
        self.locked_until = None


class RefreshToken(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A single-use, rotating refresh token (ADR-0005).

    Only the SHA-256 digest is stored. ``family_id`` groups every token derived
    from one login; presenting an already-used token revokes the whole family,
    which turns token theft into a detectable, self-limiting event.
    """

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        sa.Index("ix_refresh_tokens_user_active", "user_id", "revoked_at"),
        sa.Index("ix_refresh_tokens_family", "family_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True, index=True)
    family_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(as_uuid=True), nullable=False, default=uuid.uuid4
    )

    expires_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False, index=True)
    used_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(sa.String(120), nullable=True)

    #: Set when this token is rotated, forming an audit chain.
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("refresh_tokens.id", ondelete="SET NULL"), nullable=True
    )

    user_agent: Mapped[str | None] = mapped_column(sa.String(400), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)

    user: Mapped[User] = relationship(back_populates="refresh_tokens")

    @property
    def is_expired(self) -> bool:
        return self.expires_at <= utcnow()

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    @property
    def is_used(self) -> bool:
        return self.used_at is not None

    @property
    def is_active(self) -> bool:
        return not (self.is_expired or self.is_revoked or self.is_used)

    def revoke(self, reason: str) -> None:
        if self.revoked_at is None:
            self.revoked_at = utcnow()
            self.revoked_reason = reason


class ApiKey(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Long-lived credential for scripted access.

    Scaffolded in v1: the model, storage and management endpoints exist, and
    ``prefix`` makes keys identifiable in logs without exposing the secret.
    """

    __tablename__ = "api_keys"
    __table_args__ = (sa.Index("ix_api_keys_user_revoked", "user_id", "revoked_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    prefix: Mapped[str] = mapped_column(sa.String(32), nullable=False, unique=True, index=True)
    key_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True)
    scopes: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    last_used_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    user: Mapped[User] = relationship(back_populates="api_keys")

    @property
    def is_active(self) -> bool:
        if self.revoked_at is not None:
            return False
        return self.expires_at is None or self.expires_at > utcnow()
