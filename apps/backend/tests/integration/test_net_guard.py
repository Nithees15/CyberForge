# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""The outbound SSRF guard, including connection pinning.

The pinning tests are the interesting ones: they simulate DNS answering
differently on the second lookup — the rebinding attack — and assert the
connection still goes to the address that was validated.
"""

from __future__ import annotations

import re
import socket
from typing import Any

import pytest

from app.core.net_guard import (
    BlockedAddressError,
    ResolvedTarget,
    _is_public,
    _PinnedBackend,
    check_outbound_url,
    guarded_client,
)

# ------------------------------------------------------------- classification


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.1.2.3",
        "10.0.0.1",
        "172.16.5.4",
        "192.168.0.1",
        "169.254.169.254",  # cloud instance metadata
        "0.0.0.0",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",  # loopback wearing an IPv6 costume
        "::ffff:10.0.0.1",
        "224.0.0.1",
    ],
)
def test_non_public_addresses_are_rejected(address: str) -> None:
    assert _is_public(address) is False


@pytest.mark.parametrize("address", ["8.8.8.8", "1.1.1.1", "93.184.216.34", "2606:4700::1111"])
def test_public_addresses_are_accepted(address: str) -> None:
    assert _is_public(address) is True


def test_garbage_is_not_public() -> None:
    assert _is_public("not-an-address") is False


# ------------------------------------------------------------------- URL check


def test_a_public_host_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(None, None, None, "", ("93.184.216.34", 443))]
    )
    target = check_outbound_url("https://example.com/hook")

    assert target.host == "example.com"
    assert target.address == "93.184.216.34"
    assert target.port == 443


def test_a_host_resolving_to_a_private_address_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The classic bypass: a public *name* pointing at a private address."""
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(None, None, None, "", ("127.0.0.1", 80))]
    )
    with pytest.raises(BlockedAddressError, match=re.escape("127.0.0.1")):
        check_outbound_url("http://totally-legitimate.example/hook")


def test_a_host_with_one_bad_address_among_several_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Round-robin DNS must not let an attacker win on a retry."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [
            (None, None, None, "", ("93.184.216.34", 80)),
            (None, None, None, "", ("10.0.0.1", 80)),
        ],
    )
    with pytest.raises(BlockedAddressError):
        check_outbound_url("http://mixed.example/hook")


def test_an_unresolvable_host_is_allowed_through(monkeypatch: pytest.MonkeyPatch) -> None:
    """It cannot be reached anyway, and failing here would couple webhook
    registration to DNS being answerable at that moment."""

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise OSError("Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", boom)
    target = check_outbound_url("https://receiver.invalid/hook")
    assert target.address == ""


def test_the_escape_hatch_permits_private_addresses(
    monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(None, None, None, "", ("127.0.0.1", 80))]
    )
    original = settings.allow_private_outbound_requests
    settings.allow_private_outbound_requests = True
    try:
        assert check_outbound_url("http://localhost/hook", settings=settings).address == "127.0.0.1"
    finally:
        settings.allow_private_outbound_requests = original


# ---------------------------------------------------------------- pinning


class _RecordingBackend:
    """Stands in for the real network backend and records where it was sent."""

    def __init__(self) -> None:
        self.connections: list[tuple[str, int]] = []

    async def connect_tcp(self, host: str, port: int, **kwargs: Any) -> str:
        self.connections.append((host, port))
        return "stream"

    async def connect_unix_socket(self, path: str, **kwargs: Any) -> str:
        return "stream"

    async def sleep(self, seconds: float) -> None:
        return None


@pytest.mark.asyncio
async def test_pinning_substitutes_the_validated_address() -> None:
    """The rebinding scenario.

    The guard validated `evil.example` → 93.184.216.34. If the backend were
    allowed to resolve again it might now get 127.0.0.1. Pinning means the
    hostname never reaches a second lookup.
    """
    inner = _RecordingBackend()
    backend = _PinnedBackend({"evil.example": "93.184.216.34"}, inner)  # type: ignore[arg-type]

    await backend.connect_tcp("evil.example", 443)

    assert inner.connections == [("93.184.216.34", 443)]


@pytest.mark.asyncio
async def test_pinning_passes_through_an_unknown_host() -> None:
    """A host the guard could not resolve is forwarded unchanged; the connection
    then fails on its own rather than being silently redirected."""
    inner = _RecordingBackend()
    backend = _PinnedBackend({}, inner)  # type: ignore[arg-type]

    await backend.connect_tcp("unresolved.example", 80)

    assert inner.connections == [("unresolved.example", 80)]


@pytest.mark.asyncio
async def test_pinned_backend_refuses_unix_sockets() -> None:
    """Nothing should reach a unix socket through this backend — the Docker
    daemon listens on one."""
    backend = _PinnedBackend({}, _RecordingBackend())  # type: ignore[arg-type]

    with pytest.raises(BlockedAddressError):
        await backend.connect_unix_socket("/var/run/docker.sock")


def test_guarded_client_disables_redirects() -> None:
    """A 302 to 127.0.0.1 would walk straight past a guard that only saw the
    original URL."""
    target = ResolvedTarget(
        url="https://example.com/hook", host="example.com", address="93.184.216.34", port=443
    )
    client = guarded_client(target, timeout=5)

    assert client.follow_redirects is False


def test_guarded_client_installs_the_pinned_backend() -> None:
    target = ResolvedTarget(
        url="https://example.com/hook", host="example.com", address="93.184.216.34", port=443
    )
    client = guarded_client(target, timeout=5)

    transport = client._transport_for_url(client.build_request("GET", target.url).url)
    backend = transport._pool._network_backend  # type: ignore[attr-defined]
    assert isinstance(backend, _PinnedBackend)
