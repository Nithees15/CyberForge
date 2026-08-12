# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Authentication and authorisation schemas."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated

from pydantic import Field, field_validator, model_validator

from app.core.permissions import Role
from app.schemas.common import EmailAddress, SchemaBase, StrictSchemaBase

#: Minimum acceptable password length. Length is the dominant strength factor,
#: so the policy favours a long passphrase over character-class gymnastics —
#: the composition rules below are a floor, not the goal.
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{2,63}$")

#: Rejected outright regardless of length or composition. Checked *first* so a
#: user typing a well-known password gets the useful message ("too common")
#: rather than a length complaint they will satisfy by adding one character.
_COMMON_PASSWORDS = frozenset(
    {
        "password",
        "password1",
        "password123",
        "password1234",
        "passw0rd1234",
        "123456789012",
        "qwertyuiop12",
        "changeme",
        "changeme123",
        "changeme1234",
        "letmein12345",
        "administrator",
        "cyberforge12",
        "cyberforge123",
        "adminadmin12",
        "welcome12345",
        "iloveyou1234",
        "trustno1every",
    }
)


def validate_password_strength(value: str) -> str:
    """Enforce the password policy.

    Rules, in order: not a well-known password, length, no surrounding
    whitespace, and at least three of the four character classes.
    """
    if value.lower() in _COMMON_PASSWORDS:
        raise ValueError("Password is too common; choose something less predictable")
    if len(value) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters")
    if len(value) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"Password must be at most {PASSWORD_MAX_LENGTH} characters")
    if value.strip() != value:
        raise ValueError("Password must not start or end with whitespace")

    classes = sum(
        [
            bool(re.search(r"[a-z]", value)),
            bool(re.search(r"[A-Z]", value)),
            bool(re.search(r"\d", value)),
            bool(re.search(r"[^\w\s]", value)),
        ]
    )
    if classes < 3:
        raise ValueError(
            "Password must contain at least three of: lowercase, uppercase, digit, symbol"
        )
    return value


Password = Annotated[str, Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)]


class LoginRequest(StrictSchemaBase):
    """Login accepts either a username or an email in ``identifier``."""

    identifier: str = Field(min_length=1, max_length=320, description="Username or email address.")
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    remember_me: bool = Field(
        default=False,
        description="Extends the refresh-token lifetime. Does not affect the access token.",
    )
    mfa_code: str | None = Field(
        default=None,
        max_length=32,
        description=(
            "TOTP or recovery code. Required only when the account enforces a second factor; "
            "omitting it on such an account returns 401 with code `mfa_required`."
        ),
    )


class RefreshRequest(StrictSchemaBase):
    """Body-based refresh for non-browser clients.

    Browser sessions send nothing here — the refresh token travels in an
    httpOnly cookie (ADR-0006).
    """

    refresh_token: str | None = Field(
        default=None, description="Omit when using cookie-based authentication."
    )


class TokenResponse(SchemaBase):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Access-token lifetime in seconds.")
    expires_at: datetime
    #: Only returned to non-cookie clients; browsers receive it as a cookie.
    refresh_token: str | None = None
    csrf_token: str | None = Field(
        default=None, description="Echo this in the X-CSRF-Token header on unsafe requests."
    )


class RegisterRequest(StrictSchemaBase):
    email: EmailAddress
    username: str = Field(min_length=3, max_length=64)
    password: Password
    full_name: str | None = Field(default=None, max_length=200)

    @field_validator("username")
    @classmethod
    def _check_username(cls, value: str) -> str:
        if not _USERNAME_RE.match(value):
            raise ValueError(
                "Username must start with a letter or digit and contain only "
                "letters, digits, dots, hyphens or underscores (3–64 characters)"
            )
        return value.lower()

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        return validate_password_strength(value)

    @model_validator(mode="after")
    def _password_not_derived_from_identity(self) -> RegisterRequest:
        lowered = self.password.lower()
        if self.username.lower() in lowered or self.email.split("@")[0].lower() in lowered:
            raise ValueError("Password must not contain your username or email")
        return self


class PasswordChangeRequest(StrictSchemaBase):
    current_password: str = Field(min_length=1)
    new_password: Password

    @field_validator("new_password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        return validate_password_strength(value)

    @model_validator(mode="after")
    def _must_differ(self) -> PasswordChangeRequest:
        if self.current_password == self.new_password:
            raise ValueError("New password must differ from the current password")
        return self


class SessionInfo(SchemaBase):
    """An active refresh-token session, for the "signed-in devices" view."""

    id: str
    created_at: datetime
    expires_at: datetime
    ip_address: str | None = None
    user_agent: str | None = None
    is_current: bool = False


class PermissionMatrixResponse(SchemaBase):
    """Role â†’ permission map, consumed by the frontend to gate UI affordances."""

    roles: dict[str, list[str]]
    all_permissions: list[str]
    descriptions: dict[str, str]


class RoleInfo(SchemaBase):
    name: str
    description: str
    rank: int
    permission_count: int
    permissions: list[str]


class CurrentUserResponse(SchemaBase):
    """``/auth/me`` — identity plus the caller's effective permissions."""

    id: str
    email: str
    username: str
    full_name: str | None = None
    role: str
    is_active: bool
    is_superuser: bool
    avatar_url: str | None = None
    permissions: list[str]
    preferences: dict[str, object] = Field(default_factory=dict)
    last_login_at: datetime | None = None
    created_at: datetime

    @field_validator("role")
    @classmethod
    def _known_role(cls, value: str) -> str:
        # Unknown roles resolve to zero permissions rather than erroring, so a
        # stale role string can never lock an admin out of the users page.
        if value not in {r.value for r in Role}:
            return value
        return value
