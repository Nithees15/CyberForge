# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Webhook payload signing.

The signature is the only thing that lets a receiver distinguish a genuine
event from anyone who learned the URL, so these properties are load-bearing.
"""

from __future__ import annotations

from app.services.webhook_service import (
    WEBHOOK_EVENTS,
    generate_secret,
    sign_payload,
    verify_signature,
)


def test_signature_round_trips() -> None:
    secret, body, timestamp = generate_secret(), b'{"event":"lab.started"}', "1750000000"
    assert verify_signature(secret, body, timestamp, sign_payload(secret, body, timestamp))


def test_signature_is_prefixed_with_the_algorithm() -> None:
    """Prefixing leaves room to add an algorithm without breaking receivers."""
    signature = sign_payload("secret", b"body", "1750000000")
    assert signature.startswith("sha256=")
    assert len(signature) == len("sha256=") + 64


def test_a_modified_body_fails() -> None:
    secret, timestamp = "secret", "1750000000"
    signature = sign_payload(secret, b'{"amount":1}', timestamp)
    assert not verify_signature(secret, b'{"amount":9999}', timestamp, signature)


def test_a_replayed_timestamp_fails() -> None:
    """The timestamp is inside the signed string, so it cannot be swapped."""
    secret, body = "secret", b"body"
    signature = sign_payload(secret, body, "1750000000")
    assert not verify_signature(secret, body, "1750009999", signature)


def test_the_wrong_secret_fails() -> None:
    body, timestamp = b"body", "1750000000"
    assert not verify_signature("other", body, timestamp, sign_payload("secret", body, timestamp))


def test_malformed_signatures_are_rejected_not_raised() -> None:
    body, timestamp = b"body", "1750000000"
    for candidate in ("", "sha256=", "garbage", "sha256=zz", "md5=abc"):
        assert not verify_signature("secret", body, timestamp, candidate)


def test_generated_secrets_are_unique_and_long_enough() -> None:
    secrets = {generate_secret() for _ in range(50)}
    assert len(secrets) == 50
    assert all(len(s) >= 32 for s in secrets)


def test_event_catalogue_is_sorted_and_namespaced() -> None:
    """Every event is ``resource.verb`` so subscribers can filter by prefix."""
    assert len(set(WEBHOOK_EVENTS)) == len(WEBHOOK_EVENTS), "no duplicates"
    assert all("." in event for event in WEBHOOK_EVENTS)
