# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Enterprise identity models: MFA, identity providers, teams and custom roles.

These extend the v1 identity model (``app.models.user``) rather than replacing
it. A deployment that uses none of them behaves exactly as before — every field
here is optional and every table starts empty.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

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
    from app.models.user import User


class MfaMethod(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A second authentication factor bound to a user.

    The TOTP secret is stored encrypted at rest (see
    ``app.core.crypto.SecretBox``) rather than in plaintext, so a database dump
    alone does not let an attacker mint valid codes.
    """

    __tablename__ = "mfa_methods"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "kind", name="one_method_per_kind"),
        sa.Index("ix_mfa_methods_user_confirmed", "user_id", "confirmed_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(sa.String(24), nullable=False, default="totp")
    label: Mapped[str | None] = mapped_column(sa.String(120), nullable=True)

    #: Encrypted TOTP shared secret. Never returned by the API after enrolment.
    secret_encrypted: Mapped[str] = mapped_column(sa.Text, nullable=False)

    #: Enrolment is two-phase: a method exists but is unusable until the user
    #: proves possession by submitting a valid code. An unconfirmed method must
    #: never satisfy an MFA challenge.
    confirmed_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    #: Guards against a replayed code inside the same 30-second window.
    last_counter: Mapped[int | None] = mapped_column(sa.BigInteger, nullable=True)

    failed_attempts: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )

    user: Mapped[User] = relationship(back_populates="mfa_methods")

    @property
    def is_confirmed(self) -> bool:
        return self.confirmed_at is not None


class RecoveryCode(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A single-use MFA recovery code.

    Stored as a hash for the same reason passwords are: a recovery code is a
    credential that fully bypasses the second factor.
    """

    __tablename__ = "recovery_codes"
    __table_args__ = (sa.Index("ix_recovery_codes_user_used", "user_id", "used_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True, index=True)
    used_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    used_ip: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)

    @property
    def is_used(self) -> bool:
        return self.used_at is not None


class IdentityProvider(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """An external OIDC identity provider.

    Client secrets are encrypted at rest. Discovery metadata is cached so a
    provider outage does not immediately break sign-in for already-issued
    sessions.
    """

    __tablename__ = "identity_providers"

    slug: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    kind: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default="oidc", server_default="oidc"
    )
    enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false(), index=True
    )

    issuer: Mapped[str] = mapped_column(sa.String(500), nullable=False)
    client_id: Mapped[str] = mapped_column(sa.String(320), nullable=False)
    client_secret_encrypted: Mapped[str] = mapped_column(sa.Text, nullable=False)

    #: Explicit endpoints override discovery when a provider's well-known
    #: document is unreachable or non-standard.
    authorization_endpoint: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    token_endpoint: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    userinfo_endpoint: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    jwks_uri: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)

    scopes: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=lambda: ["openid", "profile", "email"]
    )

    #: Claim → CyberForge role. Evaluated in order; first match wins.
    #: e.g. {"groups": {"cyberforge-admins": "administrator"}}
    role_mapping: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    default_role: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default="student", server_default="student"
    )

    #: Create users on first sign-in. When false, only pre-existing accounts
    #: may authenticate through this provider.
    auto_provision: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true()
    )
    #: Restrict sign-in to these email domains. Empty means no restriction.
    allowed_domains: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )

    discovery_cache: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    discovery_fetched_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    login_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )


class Team(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """A group of users sharing labs and a resource budget.

    Deliberately *not* a tenant: teams share one deployment and one database
    scope. Full tenancy would require a discriminator on every table (ADR-0021)
    and is not what most deployments need.
    """

    __tablename__ = "teams"

    slug: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    color: Mapped[str] = mapped_column(sa.String(16), nullable=False, default="#38bdf8")

    #: Team-scoped resource ceiling. Null means "inherit the global quota".
    max_labs: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    max_running_labs: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    max_memory_mb: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    max_storage_mb: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    members: Mapped[list[TeamMember]] = relationship(
        back_populates="team", cascade="all, delete-orphan", lazy="selectin"
    )


class TeamMember(Base, TimestampMixin):
    """Membership, with a team-local role separate from the platform role."""

    __tablename__ = "team_members"

    team_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    #: ``owner`` may manage membership and the team quota; ``member`` may not.
    team_role: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default="member", server_default="member"
    )

    team: Mapped[Team] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="team_memberships")


class CustomRole(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """A deployment-defined role.

    The five built-in roles remain code constants (ADR-0007) because the
    permission matrix must be knowable without a database round-trip. Custom
    roles layer on top: a user's effective permissions are the union of their
    built-in role and any custom role assigned to them.
    """

    __tablename__ = "custom_roles"

    slug: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    #: Permission strings from the ``Permission`` catalogue. Unknown values are
    #: ignored at resolution time rather than rejected, so removing a permission
    #: from the code cannot break sign-in for users holding it.
    permissions: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    #: Optional starting point; the role inherits this built-in role's grants.
    inherits_role: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)

    is_system: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class UserRoleAssignment(Base, TimestampMixin):
    """Assignment of a custom role, optionally time-boxed.

    ``expires_at`` supports just-in-time elevation: grant a role for two hours
    with a recorded reason, and it lapses on its own.
    """

    __tablename__ = "user_role_assignments"
    __table_args__ = (sa.Index("ix_user_role_assignments_expiry", "user_id", "expires_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("custom_roles.id", ondelete="CASCADE"), primary_key=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    reason: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    granted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    @property
    def is_active(self) -> bool:
        return self.expires_at is None or self.expires_at > utcnow()
