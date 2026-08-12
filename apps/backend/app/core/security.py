# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Password hashing, JWT issuance/verification, and opaque-token helpers.

Design notes
------------
* Passwords use Argon2id (ADR-0004) behind a :class:`PasswordHasher` protocol so
  the algorithm can be replaced without touching call sites.
* Access tokens are stateless JWTs. Refresh tokens are opaque 256-bit random
  strings stored only as SHA-256 digests (ADR-0005) — this module produces and
  digests them; rotation/lifecycle lives in ``app.services.auth_service``.
* Every JWT carries ``jti`` so individual tokens can be denylisted later, and
  ``typ`` so an access token can never be replayed as a refresh token.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, Protocol, runtime_checkable

import jwt
from argon2 import PasswordHasher as Argon2Hasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings, get_settings
from app.core.errors import TokenExpiredError, TokenInvalidError

TokenType = Literal["access", "refresh", "api_key"]

ACCESS_TOKEN_TYPE: Final[TokenType] = "access"
REFRESH_TOKEN_TYPE: Final[TokenType] = "refresh"

#: Argon2id parameters. 64 MiB per hash is a deliberate ceiling — see ADR-0004.
_ARGON2_TIME_COST: Final = 2
_ARGON2_MEMORY_COST_KIB: Final = 65_536
_ARGON2_PARALLELISM: Final = 2
_ARGON2_HASH_LEN: Final = 32
_ARGON2_SALT_LEN: Final = 16


# --------------------------------------------------------------------- hashing


@runtime_checkable
class PasswordHasher(Protocol):
    """Pluggable password hashing strategy."""

    def hash(self, password: str) -> str: ...

    def verify(self, password: str, hashed: str) -> bool: ...

    def needs_rehash(self, hashed: str) -> bool: ...


class Argon2PasswordHasher:
    """Argon2id implementation of :class:`PasswordHasher`."""

    def __init__(self) -> None:
        self._hasher = Argon2Hasher(
            time_cost=_ARGON2_TIME_COST,
            memory_cost=_ARGON2_MEMORY_COST_KIB,
            parallelism=_ARGON2_PARALLELISM,
            hash_len=_ARGON2_HASH_LEN,
            salt_len=_ARGON2_SALT_LEN,
        )

    def hash(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify(self, password: str, hashed: str) -> bool:
        try:
            return self._hasher.verify(hashed, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, hashed: str) -> bool:
        """True when ``hashed`` was produced with weaker-than-current parameters."""
        try:
            return self._hasher.check_needs_rehash(hashed)
        except (InvalidHashError, ValueError):
            # Unparseable hash (e.g. a legacy bcrypt digest) — force a rehash.
            return True


_password_hasher: PasswordHasher = Argon2PasswordHasher()


def get_password_hasher() -> PasswordHasher:
    """Return the process-wide password hasher (injectable in tests)."""
    return _password_hasher


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return _password_hasher.verify(password, hashed)


def password_needs_rehash(hashed: str) -> bool:
    return _password_hasher.needs_rehash(hashed)


# ------------------------------------------------------------------------ JWT


@dataclass(frozen=True, slots=True)
class TokenPayload:
    """Decoded and validated JWT claims."""

    sub: str
    jti: str
    typ: TokenType
    exp: datetime
    iat: datetime
    role: str | None = None
    scopes: tuple[str, ...] = ()
    session_id: str | None = None
    raw: dict[str, Any] | None = None

    @property
    def user_id(self) -> uuid.UUID:
        return uuid.UUID(self.sub)


def _now() -> datetime:
    return datetime.now(UTC)


def create_access_token(
    subject: str | uuid.UUID,
    *,
    role: str | None = None,
    scopes: list[str] | tuple[str, ...] | None = None,
    session_id: str | None = None,
    expires_in: int | None = None,
    settings: Settings | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> tuple[str, datetime]:
    """Issue a signed access token.

    Returns the encoded token and its absolute expiry so callers can report
    ``expires_in`` without re-decoding.
    """
    settings = settings or get_settings()
    issued_at = _now()
    ttl = expires_in if expires_in is not None else settings.access_token_ttl_seconds
    expires_at = issued_at + timedelta(seconds=ttl)

    claims: dict[str, Any] = {
        "sub": str(subject),
        "jti": uuid.uuid4().hex,
        "typ": ACCESS_TOKEN_TYPE,
        "iat": int(issued_at.timestamp()),
        "nbf": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": settings.project_name,
    }
    if role:
        claims["role"] = role
    if scopes:
        claims["scopes"] = list(scopes)
    if session_id:
        claims["sid"] = session_id
    if extra_claims:
        claims.update(extra_claims)

    token = jwt.encode(claims, settings.secret_key, algorithm=settings.jwt_algorithm)
    return token, expires_at


def decode_token(
    token: str,
    *,
    expected_type: TokenType | None = ACCESS_TOKEN_TYPE,
    settings: Settings | None = None,
) -> TokenPayload:
    """Decode and validate a JWT.

    Raises :class:`TokenExpiredError` or :class:`TokenInvalidError`; never
    returns an unvalidated payload.
    """
    settings = settings or get_settings()
    try:
        claims = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.project_name,
            options={"require": ["exp", "iat", "sub", "jti"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise TokenExpiredError() from exc
    except jwt.InvalidTokenError as exc:
        raise TokenInvalidError(f"Token validation failed: {exc}") from exc

    token_type = claims.get("typ")
    if expected_type is not None and token_type != expected_type:
        raise TokenInvalidError(f"Expected a '{expected_type}' token, got '{token_type}'")

    try:
        subject = str(claims["sub"])
        uuid.UUID(subject)
    except (KeyError, ValueError) as exc:
        raise TokenInvalidError("Token subject is not a valid user identifier") from exc

    return TokenPayload(
        sub=subject,
        jti=str(claims["jti"]),
        typ=token_type,  # type: ignore[arg-type]
        exp=datetime.fromtimestamp(claims["exp"], tz=UTC),
        iat=datetime.fromtimestamp(claims["iat"], tz=UTC),
        role=claims.get("role"),
        scopes=tuple(claims.get("scopes", ())),
        session_id=claims.get("sid"),
        raw=claims,
    )


# -------------------------------------------------------------- opaque tokens


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a URL-safe cryptographically random token (256 bits by default)."""
    return secrets.token_urlsafe(nbytes)


def hash_opaque_token(token: str) -> str:
    """Digest an opaque token for storage. Refresh tokens are never stored raw."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def compare_digest(left: str, right: str) -> bool:
    """Constant-time string comparison."""
    return hmac.compare_digest(left, right)


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def generate_api_key() -> tuple[str, str, str]:
    """Generate an API key.

    Returns ``(full_key, prefix, digest)``. Only the prefix and the digest are
    persisted; the full key is shown to the user exactly once.
    """
    raw = secrets.token_urlsafe(32)
    prefix = f"cfk_{secrets.token_hex(4)}"
    full = f"{prefix}.{raw}"
    return full, prefix, hash_opaque_token(full)
