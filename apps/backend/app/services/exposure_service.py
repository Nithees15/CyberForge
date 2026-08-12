# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Time-boxed, one-click exposure of a lab service to the host.

Isolation is the default (ADR-0033). This is the sanctioned way to open one hole
in it, on purpose, with a record of who decided so and when it closes
(ADR-0063).

**The backend never joins a lab network.** The earlier idea — attach the API to
a lab network to proxy in — is withdrawn: attaching is *symmetric*, giving every
container on that network a route back to the API, which binds `0.0.0.0`. Lab
containers are deliberately vulnerable and often attacker-controlled. So exposure
publishes a host port on a **dedicated routed network** — the mechanism the
platform already validates — rather than bridging the backend to the lab.

Exposure works by rewriting the service's own spec: it flips the service's
network to a routed one and adds a published port, then restarts that lab so the
change takes effect (a published port is fixed at container-create time, so a
restart is unavoidable). Revoking reverts both. Every exposure has a required
reason and a mandatory expiry, and a recurring job reaps the expired ones.
"""

from __future__ import annotations

import socket
import uuid
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.enums import AuditAction, LabStatus
from app.models.exposure import Exposure
from app.models.lab import Lab
from app.models.user import User
from app.repositories.lab import LabRepository
from app.services.audit_service import EventRecorder, RequestContext

logger = get_logger(__name__)

#: The routed network an exposed service is moved onto. Named per lab, never the
#: main `cyberforge` network that carries Postgres, Redis and MinIO.
EXPOSURE_NETWORK_PREFIX = "cf-exposed"

#: Host port range exposures allocate from. Above the registered range, so a
#: collision with a system service is unlikely.
PORT_RANGE = range(21000, 21100)


class ExposureService:
    """Creates, revokes and reaps exposures."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.labs = LabRepository(session)
        self.events = EventRecorder(session)

    async def create(
        self,
        lab: Lab,
        *,
        service_name: str,
        container_port: int,
        reason: str,
        ttl_minutes: int,
        actor: User,
        request: RequestContext | None = None,
    ) -> tuple[Exposure, bool]:
        """Record and apply an exposure.

        Returns the row and whether a lab restart is needed to make it live —
        which it always is, but the caller decides whether to do it now.
        """
        self._require_enabled()
        if lab.status_enum is not LabStatus.RUNNING:
            raise ConflictError(
                "Only a running lab can have a service exposed.", code="invalid_state_transition"
            )

        service = next((s for s in lab.services if s.name == service_name), None)
        if service is None:
            raise NotFoundError("Service", service_name)

        active = await self._active_for_service(service.id)
        if active is not None:
            raise ConflictError(
                f"'{service_name}' is already exposed on port {active.host_port}.",
                code="already_exposed",
            )

        host_port = await self._free_port()
        network_name = f"{EXPOSURE_NETWORK_PREFIX}-{lab.slug}"[:60]

        # Rewrite the service spec: a routed network plus the published port.
        # The ADR-0033 guard checks published-port-on-internal-network at start,
        # so moving to a routed network here is what keeps that guard satisfied.
        self._ensure_routed_network(lab, network_name)
        if network_name not in (service.networks or []):
            service.networks = [*(service.networks or []), network_name]
        service.ports = [
            *(service.ports or []),
            {"host": host_port, "container": container_port, "protocol": "tcp"},
        ]

        exposure = Exposure(
            lab_id=lab.id,
            service_id=service.id,
            service_name=service_name,
            host_port=host_port,
            container_port=container_port,
            network_name=network_name,
            reason=reason,
            expires_at=utcnow() + timedelta(minutes=ttl_minutes),
            created_by_id=actor.id,
        )
        self.session.add(exposure)
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.EXPOSURE_CREATED,
            verb="exposed",
            summary=(
                f"{actor.display_name} exposed '{service_name}' in lab '{lab.name}' "
                f"on host port {host_port} until {exposure.expires_at:%Y-%m-%d %H:%M} UTC"
            ),
            actor=actor,
            resource_type="exposure",
            resource_id=exposure.id,
            resource_label=f"{lab.name}/{service_name}",
            icon="globe",
            # Opening a hole in the isolation default is exactly the kind of
            # thing a filtered audit view should surface.
            severity="warning",
            context={
                "lab_id": str(lab.id),
                "host_port": host_port,
                "container_port": container_port,
                "reason": reason,
                "expires_at": exposure.expires_at.isoformat(),
            },
            request=request,
        )
        return exposure, True

    async def revoke(
        self,
        exposure: Exposure,
        *,
        reason: str,
        actor: User | None = None,
        request: RequestContext | None = None,
    ) -> bool:
        """Close an exposure and revert the spec change.

        Returns whether a restart is needed to remove the published port — it is,
        if the lab is still running.
        """
        if exposure.status != "active":
            return False

        lab = await self.labs.get_full(exposure.lab_id)
        needs_restart = False
        if lab is not None:
            service = next((s for s in lab.services if s.id == exposure.service_id), None)
            if service is not None:
                service.ports = [
                    p for p in (service.ports or []) if p.get("host") != exposure.host_port
                ]
                if exposure.network_name:
                    service.networks = [
                        n for n in (service.networks or []) if n != exposure.network_name
                    ]
                needs_restart = lab.status_enum is LabStatus.RUNNING

        exposure.status = "revoked"
        exposure.revoked_at = utcnow()
        exposure.revoked_reason = reason[:200]
        await self.session.flush()

        if actor is not None:
            await self.events.emit(
                action=AuditAction.EXPOSURE_REVOKED,
                verb="revoked exposure of",
                summary=f"{actor.display_name} revoked the exposure of '{exposure.service_name}'",
                actor=actor,
                resource_type="exposure",
                resource_id=exposure.id,
                resource_label=exposure.service_name,
                icon="globe",
                context={"reason": reason},
                request=request,
            )
        return needs_restart

    async def reap(self) -> int:
        """Revoke every exposure past its expiry. Run by a recurring job.

        A time-boxed hole that outlives its box is just a hole, so this is the
        mechanism that makes the expiry mean something.
        """
        expired = (
            (
                await self.session.execute(
                    sa.select(Exposure).where(
                        Exposure.status == "active", Exposure.expires_at < utcnow()
                    )
                )
            )
            .scalars()
            .all()
        )
        for exposure in expired:
            await self.revoke(exposure, reason="expired")
            exposure.status = "expired"  # distinct from a manual revoke
        await self.session.flush()
        if expired:
            logger.info("exposures_reaped", count=len(expired))
        return len(expired)

    async def list_active(self, *, lab_id: uuid.UUID | None = None) -> list[Exposure]:
        statement = sa.select(Exposure).where(Exposure.status == "active")
        if lab_id is not None:
            statement = statement.where(Exposure.lab_id == lab_id)
        result = await self.session.execute(statement.order_by(Exposure.created_at.desc()))
        return list(result.scalars().all())

    async def get(self, exposure_id: uuid.UUID) -> Exposure:
        row = await self.session.get(Exposure, exposure_id)
        if row is None:
            raise NotFoundError("Exposure", exposure_id)
        return row

    # ------------------------------------------------------------- internals
    def _require_enabled(self) -> None:
        if not self.settings.exposure_enabled:
            raise ConflictError(
                "Exposing lab services is disabled on this server. It opens a hole in the "
                "isolation default, so it is off unless CYBERFORGE_EXPOSURE_ENABLED=1.",
                code="exposure_disabled",
            )

    async def _active_for_service(self, service_id: uuid.UUID) -> Exposure | None:
        active: Exposure | None = await self.session.scalar(
            sa.select(Exposure).where(
                Exposure.service_id == service_id, Exposure.status == "active"
            )
        )
        return active

    def _ensure_routed_network(self, lab: Lab, network_name: str) -> None:
        """Declare the exposure network on the lab as **routed**, not internal.

        Idempotent. An `internal: True` network here would silently drop the
        published port at start — the exact trap ADR-0033 exists to catch — so
        it is declared explicitly non-internal.
        """
        specs = list(lab.networks_spec or [])
        if any(n.get("name") == network_name for n in specs):
            return
        specs.append({"name": network_name, "internal": False, "exposure": True})
        lab.networks_spec = specs

    async def _free_port(self) -> int:
        """A host port not already claimed by an active exposure and not in use.

        Checks the database first (cheap, and covers exposures not yet started),
        then confirms the OS is not already listening — a port free in our
        records but taken by something else would fail at container start.
        """
        taken = set(
            (
                await self.session.execute(
                    sa.select(Exposure.host_port).where(Exposure.status == "active")
                )
            )
            .scalars()
            .all()
        )
        for port in PORT_RANGE:
            if port in taken:
                continue
            if not _port_in_use(port):
                return port
        raise ConflictError(
            "No free host port is available for an exposure. Revoke an existing one first.",
            code="no_free_port",
        )


def _port_in_use(port: int) -> bool:
    """True if something is already bound to the port on the host.

    A best-effort check: it races an exposure starting a container, but the
    ADR-0033 start guard catches a genuine collision loudly, so this only needs
    to avoid the common case.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
            return False
        except OSError:
            return True


def _exposure_summary(exposure: Exposure) -> dict[str, Any]:
    return {
        "id": str(exposure.id),
        "lab_id": str(exposure.lab_id),
        "service_name": exposure.service_name,
        "host_port": exposure.host_port,
        "container_port": exposure.container_port,
        "url": exposure.url,
        "status": exposure.status,
        "reason": exposure.reason,
        "expires_at": exposure.expires_at,
        "created_at": exposure.created_at,
    }
