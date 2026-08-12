# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Outbound request guard (SSRF defence).

CyberForge makes server-side HTTP requests to URLs that users supply: webhook
receivers and OIDC issuers. Without a guard those become a proxy into whatever
the server can reach — the Docker daemon, the database, cloud instance metadata
at 169.254.169.254, or any internal service — and the webhook path is worse than
blind, because the response body is stored and readable through the deliveries
endpoint.

The check resolves the hostname and rejects any address outside the public
unicast range.

It is not proof against DNS rebinding: the HTTP client resolves again when it
connects, so a name that answers differently on the second lookup would slip
past. Closing that needs connection-level pinning, which httpx does not expose;
the guard raises the cost of the attack rather than eliminating it, and that
limitation is stated here rather than left implied.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from httpcore._backends.base import AsyncNetworkBackend, AsyncNetworkStream

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.logging import get_logger

logger = get_logger(__name__)

ALLOWED_SCHEMES = frozenset({"http", "https"})

#: Ports that are never a legitimate webhook receiver but are attractive targets.
BLOCKED_PORTS = frozenset({22, 23, 25, 445, 3306, 5432, 6379, 9200, 11211, 27017})


class BlockedAddressError(AppError):
    """The target resolves to an address the server refuses to contact."""

    status_code = 400
    code = "blocked_address"
    title = "Destination not permitted"


@dataclass(frozen=True, slots=True)
class ResolvedTarget:
    """A URL that passed the guard, plus the address it resolved to."""

    url: str
    host: str
    address: str
    port: int


def _is_public(address: str) -> bool:
    """Whether an address is public unicast.

    Rejects loopback, private, link-local (which covers cloud metadata),
    multicast, reserved and unspecified ranges. IPv4-mapped IPv6 is unwrapped
    first, so ``::ffff:127.0.0.1`` cannot be used to smuggle loopback past an
    IPv4-only check.
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _resolve(host: str, port: int) -> list[str]:
    """Resolve a host, or return nothing if it does not resolve.

    A name that does not resolve cannot be reached, so the request fails on its
    own. Treating that as a *block* would make webhook registration depend on
    DNS being answerable at that moment, which is a worse failure mode than
    letting the delivery attempt report the error.
    """
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        logger.info("outbound_host_unresolvable", host=host, error=str(exc))
        return []
    return sorted({str(info[4][0]) for info in infos})


def check_outbound_url(url: str, *, settings: Settings | None = None) -> ResolvedTarget:
    """Validate a user-supplied URL before the server fetches it.

    Raises :class:`BlockedAddressError` when the target is not a public host.
    Returns the resolved address so the caller can pin the connection to it.
    """
    settings = settings or get_settings()

    parsed = urlparse(url)
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise BlockedAddressError(
            f"Only http and https are permitted, not '{parsed.scheme or 'a relative URL'}'"
        )
    if not parsed.hostname:
        raise BlockedAddressError("The URL has no host")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if port in BLOCKED_PORTS:
        raise BlockedAddressError(f"Port {port} is not a permitted destination")

    # An escape hatch for development and for deployments whose receivers
    # genuinely live on the same private network. Off by default: turning it on
    # re-opens SSRF to everything the server can reach.
    addresses = _resolve(parsed.hostname, port)
    first = addresses[0] if addresses else ""

    if settings.allow_private_outbound_requests:
        return ResolvedTarget(url=url, host=parsed.hostname, address=first, port=port)

    blocked = [address for address in addresses if not _is_public(address)]
    if blocked:
        logger.warning(
            "outbound_request_blocked",
            host=parsed.hostname,
            addresses=addresses,
            blocked=blocked,
        )
        raise BlockedAddressError(
            f"'{parsed.hostname}' resolves to {blocked[0]}, which is a private, loopback or "
            "link-local address. Set CYBERFORGE_ALLOW_PRIVATE_OUTBOUND_REQUESTS=true only if "
            "you intend the server to reach internal hosts."
        )

    return ResolvedTarget(url=url, host=parsed.hostname, address=first, port=port)


# ---------------------------------------------------------------- pinning


class _PinnedBackend(AsyncNetworkBackend):
    """Network backend that connects only to pre-validated addresses.

    ``connect_tcp`` receives the *hostname*, which the default backend would
    resolve itself — a second lookup that can legitimately answer differently
    from the one the guard checked. That gap is DNS rebinding. Substituting the
    validated address here removes the second lookup entirely.

    TLS is unaffected: httpcore performs the handshake after this returns, using
    the original hostname for SNI and certificate verification, so pinning does
    not weaken certificate checking.
    """

    def __init__(self, pinned: dict[str, str], inner: AsyncNetworkBackend) -> None:
        self._pinned = pinned
        self._inner = inner

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> AsyncNetworkStream:
        target = self._pinned.get(host, host)
        if target != host:
            logger.debug("outbound_connection_pinned", host=host, address=target)
        return await self._inner.connect_tcp(
            target,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self, path: str, timeout: float | None = None, socket_options: Any = None
    ) -> AsyncNetworkStream:
        # Never reached for http/https targets; refused rather than forwarded so
        # a future caller cannot use this backend to reach a unix socket.
        raise BlockedAddressError("Unix socket connections are not permitted here")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def guarded_client(target: ResolvedTarget, *, timeout: float) -> httpx.AsyncClient:
    """An HTTP client pinned to the address the guard validated.

    Redirects are disabled: a 302 to ``127.0.0.1`` would otherwise walk straight
    past the check, since the guard only ever saw the original URL.
    """
    pinned: dict[str, str] = {target.host: target.address} if target.address else {}
    transport = httpx.AsyncHTTPTransport()
    # Reach into the pool's backend rather than reimplementing the transport:
    # the goal is to change where it connects, not how it speaks HTTP.
    pool = transport._pool
    pool._network_backend = _PinnedBackend(pinned, pool._network_backend)

    return httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False)
