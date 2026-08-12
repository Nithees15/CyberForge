# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Password hashing, JWT issuance and opaque-token helpers."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import get_settings
from app.core.errors import TokenExpiredError, TokenInvalidError
from app.core.security import (
    ACCESS_TOKEN_TYPE,
    REFRESH_TOKEN_TYPE,
    compare_digest,
    create_access_token,
    decode_token,
    generate_api_key,
    generate_opaque_token,
    hash_opaque_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)

pytestmark = pytest.mark.unit


class TestPasswordHashing:
    def test_hash_then_verify_round_trips(self) -> None:
        hashed = hash_password("correct horse battery staple")
        assert verify_password("correct horse battery staple", hashed)

    def test_wrong_password_is_rejected(self) -> None:
        hashed = hash_password("correct horse battery staple")
        assert not verify_password("wrong password", hashed)

    def test_hashes_are_salted(self) -> None:
        """Identical passwords must not produce identical digests."""
        assert hash_password("same password") != hash_password("same password")

    def test_uses_argon2id(self) -> None:
        assert hash_password("x").startswith("$argon2id$")

    def test_verify_tolerates_a_malformed_hash(self) -> None:
        """A corrupt stored hash must return False, not raise — otherwise one
        bad row turns a failed login into a 500."""
        assert not verify_password("anything", "not-a-valid-hash")
        assert not verify_password("anything", "")

    def test_current_parameters_do_not_need_rehash(self) -> None:
        assert not password_needs_rehash(hash_password("x"))

    def test_unparseable_hash_is_flagged_for_rehash(self) -> None:
        """A legacy bcrypt digest should be upgraded on next successful login."""
        assert password_needs_rehash("$2b$12$abcdefghijklmnopqrstuv")

    def test_long_passwords_are_not_truncated(self) -> None:
        """bcrypt silently truncates at 72 bytes; Argon2 must not (ADR-0004)."""
        base = "a" * 100
        hashed = hash_password(base + "DIFFERENT_SUFFIX_1")
        assert not verify_password(base + "DIFFERENT_SUFFIX_2", hashed)

    def test_unicode_passwords_work(self) -> None:
        password = "пароль-密码-🔐-Ω"
        assert verify_password(password, hash_password(password))


class TestAccessTokens:
    def test_issued_token_decodes_back(self) -> None:
        user_id = uuid.uuid4()
        token, expires_at = create_access_token(user_id, role="researcher", scopes=["lab:read"])

        payload = decode_token(token)
        assert payload.user_id == user_id
        assert payload.role == "researcher"
        assert payload.scopes == ("lab:read",)
        assert payload.typ == ACCESS_TOKEN_TYPE
        assert expires_at > datetime.now(UTC)

    def test_each_token_has_a_unique_jti(self) -> None:
        user_id = uuid.uuid4()
        first, _ = create_access_token(user_id)
        second, _ = create_access_token(user_id)
        assert decode_token(first).jti != decode_token(second).jti

    def test_expired_token_is_rejected(self) -> None:
        token, _ = create_access_token(uuid.uuid4(), expires_in=-10)
        with pytest.raises(TokenExpiredError):
            decode_token(token)

    def test_tampered_signature_is_rejected(self) -> None:
        token, _ = create_access_token(uuid.uuid4())
        tampered = f"{token[:-6]}AAAAAA"
        with pytest.raises(TokenInvalidError):
            decode_token(tampered)

    def test_token_signed_with_another_key_is_rejected(self) -> None:
        settings = get_settings()
        forged = jwt.encode(
            {
                "sub": str(uuid.uuid4()),
                "jti": "forged",
                "typ": ACCESS_TOKEN_TYPE,
                "iat": int(datetime.now(UTC).timestamp()),
                "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
                "iss": settings.project_name,
            },
            "an-entirely-different-signing-key",
            algorithm="HS256",
        )
        with pytest.raises(TokenInvalidError):
            decode_token(forged)

    def test_refresh_token_cannot_be_replayed_as_an_access_token(self) -> None:
        """The `typ` claim is what stops a long-lived token being used as a
        short-lived one."""
        token, _ = create_access_token(uuid.uuid4())
        with pytest.raises(TokenInvalidError):
            decode_token(token, expected_type=REFRESH_TOKEN_TYPE)

    def test_non_uuid_subject_is_rejected(self) -> None:
        settings = get_settings()
        token = jwt.encode(
            {
                "sub": "not-a-uuid",
                "jti": "x",
                "typ": ACCESS_TOKEN_TYPE,
                "iat": int(datetime.now(UTC).timestamp()),
                "exp": int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
                "iss": settings.project_name,
            },
            settings.secret_key,
            algorithm="HS256",
        )
        with pytest.raises(TokenInvalidError):
            decode_token(token)

    def test_none_algorithm_is_rejected(self) -> None:
        """The classic JWT downgrade attack must not work."""
        header = "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0"
        body = "eyJzdWIiOiJhZG1pbiJ9"
        with pytest.raises(TokenInvalidError):
            decode_token(f"{header}.{body}.")

    def test_garbage_is_rejected(self) -> None:
        for value in ["", "not.a.token", "a.b.c.d"]:
            with pytest.raises(TokenInvalidError):
                decode_token(value)


class TestOpaqueTokens:
    def test_tokens_are_unique_and_long(self) -> None:
        tokens = {generate_opaque_token() for _ in range(200)}
        assert len(tokens) == 200
        assert all(len(token) >= 32 for token in tokens)

    def test_hashing_is_deterministic(self) -> None:
        token = generate_opaque_token()
        assert hash_opaque_token(token) == hash_opaque_token(token)

    def test_different_tokens_hash_differently(self) -> None:
        assert hash_opaque_token("a") != hash_opaque_token("b")

    def test_hash_is_sha256_hex(self) -> None:
        digest = hash_opaque_token("x")
        assert len(digest) == 64
        assert all(character in "0123456789abcdef" for character in digest)

    def test_compare_digest_matches_correctly(self) -> None:
        assert compare_digest("abc", "abc")
        assert not compare_digest("abc", "abd")


class TestApiKeys:
    def test_generated_key_has_prefix_and_digest(self) -> None:
        full, prefix, digest = generate_api_key()
        assert full.startswith(prefix)
        assert prefix.startswith("cfk_")
        assert digest == hash_opaque_token(full)

    def test_keys_are_unique(self) -> None:
        prefixes = {generate_api_key()[1] for _ in range(100)}
        assert len(prefixes) == 100
