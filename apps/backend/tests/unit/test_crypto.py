# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Encryption at rest.

These tests pin the properties that make ``SecretBox`` worth having at all:
authenticated encryption, non-determinism, purpose separation, and failure on
tampering rather than silent corruption.
"""

from __future__ import annotations

import base64

import pytest

from app.core.crypto import DecryptionError, SecretBox, idp_secrets, totp_secrets, webhook_secrets


def test_round_trip() -> None:
    box = SecretBox("unit-test")
    assert box.decrypt(box.encrypt("JBSWY3DPEHPK3PXP")) == "JBSWY3DPEHPK3PXP"


def test_ciphertext_carries_a_scheme_version() -> None:
    """Versioned so the scheme can change without ambiguity about old values."""
    assert SecretBox("unit-test").encrypt("value").startswith("v1:")


def test_ciphertext_is_not_deterministic() -> None:
    """A fresh nonce per encryption — otherwise identical secrets are linkable."""
    box = SecretBox("unit-test")
    assert box.encrypt("same") != box.encrypt("same")


def test_tampering_is_detected() -> None:
    """AES-GCM authenticates: a flipped bit must fail, not decrypt to garbage."""
    box = SecretBox("unit-test")
    _, _, blob = box.encrypt("sensitive").partition(":")

    raw = bytearray(base64.urlsafe_b64decode(blob.encode()))
    raw[-1] ^= 0x01
    tampered = "v1:" + base64.urlsafe_b64encode(bytes(raw)).decode()

    with pytest.raises(DecryptionError):
        box.decrypt(tampered)


def test_purposes_do_not_share_keys() -> None:
    """HKDF info separation: a TOTP secret must not decrypt as an IdP secret.

    Without this, an attacker able to write one column could move ciphertext
    into another and have it accepted.
    """
    with pytest.raises(DecryptionError):
        idp_secrets.decrypt(totp_secrets.encrypt("shared-plaintext"))

    with pytest.raises(DecryptionError):
        webhook_secrets.decrypt(idp_secrets.encrypt("shared-plaintext"))


def test_empty_string_round_trips() -> None:
    box = SecretBox("unit-test")
    assert box.decrypt(box.encrypt("")) == ""


def test_unicode_round_trips() -> None:
    box = SecretBox("unit-test")
    value = "pässwörd-🔐-日本語"
    assert box.decrypt(box.encrypt(value)) == value


@pytest.mark.parametrize("candidate", ["", "not-base64!!!", "v1:AAAA", "v2:AAAA", "plaintext"])
def test_garbage_input_raises_decryption_error(candidate: str) -> None:
    """Malformed input must not surface as a base64 or index error."""
    with pytest.raises(DecryptionError):
        SecretBox("unit-test").decrypt(candidate)
