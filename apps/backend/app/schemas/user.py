# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""User management schemas."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from app.core.permissions import Role
from app.schemas.auth import Password, validate_password_strength
from app.schemas.common import EmailAddress, SchemaBase, StrictSchemaBase

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{2,63}$")


class UserBase(StrictSchemaBase):
    email: EmailAddress
    username: str = Field(min_length=3, max_length=64)
    full_name: str | None = Field(default=None, max_length=200)
    role: Role = Role.STUDENT
    is_active: bool = True

    @field_validator("username")
    @classmethod
    def _check_username(cls, value: str) -> str:
        if not _USERNAME_RE.match(value):
            raise ValueError("Username must be 3–64 characters of letters, digits, '.', '-' or '_'")
        return value.lower()

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class UserCreate(UserBase):
    password: Password
    is_superuser: bool = False
    bio: str | None = Field(default=None, max_length=2000)

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        return validate_password_strength(value)


class UserUpdate(StrictSchemaBase):
    """Partial update. Every field is optional; omitted fields are untouched."""

    email: EmailAddress | None = None
    username: str | None = Field(default=None, min_length=3, max_length=64)
    full_name: str | None = Field(default=None, max_length=200)
    role: Role | None = None
    is_active: bool | None = None
    is_superuser: bool | None = None
    avatar_url: str | None = Field(default=None, max_length=500)
    bio: str | None = Field(default=None, max_length=2000)

    @field_validator("username")
    @classmethod
    def _check_username(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _USERNAME_RE.match(value):
            raise ValueError("Username must be 3–64 characters of letters, digits, '.', '-' or '_'")
        return value.lower()


class UserProfileUpdate(StrictSchemaBase):
    """What a user may change about *themselves* — deliberately excludes role,
    ``is_active`` and ``is_superuser`` so privilege escalation is impossible
    through the self-service endpoint."""

    full_name: str | None = Field(default=None, max_length=200)
    avatar_url: str | None = Field(default=None, max_length=500)
    bio: str | None = Field(default=None, max_length=2000)
    preferences: dict[str, Any] | None = None


class UserResponse(SchemaBase):
    id: str
    email: str
    username: str
    full_name: str | None = None
    role: str
    is_active: bool
    is_superuser: bool
    is_verified: bool
    avatar_url: str | None = None
    bio: str | None = None
    last_login_at: datetime | None = None
    last_seen_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class UserDetailResponse(UserResponse):
    """Administrator view — adds security state and owned-resource counts."""

    preferences: dict[str, Any] = Field(default_factory=dict)
    failed_login_count: int = 0
    locked_until: datetime | None = None
    is_locked: bool = False
    permissions: list[str] = Field(default_factory=list)
    lab_count: int = 0
    active_session_count: int = 0
    #: Set when the account is soft-deleted. Exposed so an administrator can see
    #: which accounts the restore endpoint actually applies to.
    deleted_at: datetime | None = None


class UserStatsResponse(SchemaBase):
    total: int
    active: int
    inactive: int
    locked: int
    by_role: dict[str, int]
    created_last_30_days: int


class AdminPasswordResetRequest(StrictSchemaBase):
    """Administrator-initiated password reset.

    Always revokes the target's sessions — resetting a password because of a
    suspected compromise is pointless if existing refresh tokens survive.
    """

    new_password: Password
    revoke_sessions: bool = True

    @field_validator("new_password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        return validate_password_strength(value)


class ApiKeyCreate(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=list)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class ApiKeyResponse(SchemaBase):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    last_used_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class ApiKeyCreatedResponse(ApiKeyResponse):
    """Returned exactly once, at creation. The secret is never retrievable again."""

    key: str = Field(description="Full API key. Store it now — it cannot be shown again.")
