# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Application-level encryption for secrets stored in the database.

Some values must be *recoverable*, not just verifiable — a TOTP shared secret
has to be readable to generate a comparison code, and an OIDC client secret has
to be readable to complete a token exchange. Hashing them is not an option, so
they are encrypted at rest instead.

The key is derived from ``CYBERFORGE_SECRET_KEY`` via HKDF with a distinct
``info`` label per purpose, so the encryption key is not the JWT signing key
even though both come from one configured secret. Rotating the secret key
invalidates existing ciphertexts, which is documented as a rotation procedure
rather than left as a surprise.

Uses AES-256-GCM: authenticated, so a tampered ciphertext fails loudly rather
than decrypting to garbage.
"""

from __future__ import annotations

import base64
import os
from functools import lru_cache

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import get_settings
from app.core.errors import AppError

#: Version prefix on every ciphertext, so the scheme can change without
#: ambiguity about how an existing value was encrypted.
_SCHEME = "v1"
_NONCE_BYTES = 12


class DecryptionError(AppError):
    """Ciphertext could not be authenticated or decrypted."""

    status_code = 500
    code = "decryption_failed"
    title = "Could not decrypt a stored secret"

    def __init__(
        self,
        detail: str = (
            "A stored secret could not be decrypted. This usually means "
            "CYBERFORGE_SECRET_KEY changed after the value was written."
        ),
    ) -> None:
        super().__init__(detail)


@lru_cache(maxsize=8)
def _derive_key(purpose: str) -> bytes:
    """Derive a 256-bit key for one purpose from the configured secret."""
    settings = get_settings()
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"cyberforge-secret-box-v1",
        info=f"cyberforge:{purpose}".encode(),
    )
    return hkdf.derive(settings.secret_key.encode("utf-8"))


class SecretBox:
    """Encrypt and decrypt a value for a named purpose.

    Purposes are isolated: a ciphertext produced for ``totp`` cannot be
    decrypted with the ``oidc`` key, so a bug that crosses them fails closed.
    """

    def __init__(self, purpose: str) -> None:
        self._purpose = purpose

    def encrypt(self, plaintext: str) -> str:
        key = _derive_key(self._purpose)
        nonce = os.urandom(_NONCE_BYTES)
        ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
        blob = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return f"{_SCHEME}:{blob}"

    def decrypt(self, token: str) -> str:
        try:
            scheme, _, blob = token.partition(":")
            if scheme != _SCHEME or not blob:
                raise ValueError(f"unsupported ciphertext scheme {scheme!r}")
            raw = base64.urlsafe_b64decode(blob.encode("ascii"))
            nonce, ciphertext = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
            key = _derive_key(self._purpose)
            return AESGCM(key).decrypt(nonce, ciphertext, None).decode("utf-8")
        except DecryptionError:
            raise
        except Exception as exc:
            raise DecryptionError() from exc


#: Pre-built boxes for the purposes the application uses.
totp_secrets = SecretBox("totp")
idp_secrets = SecretBox("oidc-client-secret")
webhook_secrets = SecretBox("webhook")


def reset_key_cache() -> None:
    """Clear the derived-key cache. Used by tests that change the secret key."""
    _derive_key.cache_clear()
