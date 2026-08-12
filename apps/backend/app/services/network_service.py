# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Virtual network management and topology generation (ADR-0024)."""

from __future__ import annotations

import ipaddress
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AlreadyExistsError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.pagination import Page, PageParams
from app.db.base import utcnow
from app.models.enums import AuditAction, FirewallProtocol
from app.models.lab import Lab
from app.models.network import FirewallRule, Network
from app.models.user import User
from app.repositories.infrastructure import FirewallRuleRepository, NetworkRepository
from app.repositories.lab import LabRepository
from app.schemas.network import (
    FirewallRuleCreate,
    FirewallRuleUpdate,
    NetworkCreate,
    NetworkUpdate,
)
from app.services.audit_service import EventRecorder, RequestContext
from app.services.docker import DockerAdapter, NetworkSpec, get_docker

logger = get_logger(__name__)

#: An internal Docker network genuinely blocks external routing, so rules on it
#: are enforced. Rules on routed networks are recorded but not packet-filtered.
ENFORCEMENT_DOCKER = "docker_internal"
ENFORCEMENT_ADVISORY = "advisory"


class NetworkService:
    """Manages CyberForge networks and their Docker counterparts."""

    def __init__(
        self,
        session: AsyncSession,
        docker: DockerAdapter | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.docker = docker or get_docker()
        self.repo = NetworkRepository(session)
        self.rules = FirewallRuleRepository(session)
        self.labs = LabRepository(session)
        self.events = EventRecorder(session)

    # ------------------------------------------------------------------ read
    async def get(self, network_id: uuid.UUID) -> Network:
        network = await self.repo.get(network_id)
        if network is None:
            raise NotFoundError("Network", network_id)
        return network

    async def list_networks(
        self, params: PageParams, *, lab_id: uuid.UUID | None = None, driver: str | None = None
    ) -> Page[Network]:
        return await self.repo.paginate(params, lab_id=lab_id, driver=driver)

    # -------------------------------------------------------- subnet safety
    async def _assert_subnet_free(
        self, subnet: str, *, exclude_id: uuid.UUID | None = None
    ) -> None:
        """Reject overlapping subnets.

        Two lab networks sharing address space produce routing behaviour that is
        confusing to debug and can silently break isolation, so overlap is
        rejected up front rather than discovered later.
        """
        candidate = ipaddress.ip_network(subnet, strict=False)
        for network_id, existing_subnet in await self.repo.all_subnets(exclude_id=exclude_id):
            try:
                existing = ipaddress.ip_network(existing_subnet, strict=False)
            except ValueError:
                continue
            if candidate.overlaps(existing):
                raise ConflictError(
                    f"Subnet {subnet} overlaps {existing_subnet}, which is already in use "
                    f"by another network.",
                    extra={"conflicting_network_id": str(network_id)},
                )

    # ---------------------------------------------------------------- create
    async def create(
        self, payload: NetworkCreate, *, actor: User, request: RequestContext | None = None
    ) -> Network:
        if await self.repo.get_by_name(payload.name, include_deleted=True):
            raise AlreadyExistsError("Network", "name", payload.name)
        if payload.subnet:
            await self._assert_subnet_free(payload.subnet)

        lab: Lab | None = None
        if payload.lab_id:
            lab = await self.labs.get(uuid.UUID(payload.lab_id))
            if lab is None:
                raise NotFoundError("Lab", payload.lab_id)

        network = Network(
            name=payload.name,
            description=payload.description,
            driver=payload.driver.value,
            subnet=payload.subnet,
            gateway=payload.gateway,
            ip_range=payload.ip_range,
            internal=payload.internal,
            attachable=payload.attachable,
            enable_ipv6=payload.enable_ipv6,
            labels=payload.labels,
            options=payload.options,
            lab_id=lab.id if lab else None,
            created_by_id=actor.id,
        )
        self.session.add(network)
        await self.session.flush()

        if payload.provision and self.docker.available:
            await self._provision(network)

        await self.events.emit(
            action=AuditAction.NETWORK_CREATED,
            verb="created a network",
            summary=f"{actor.display_name} created network '{network.name}'",
            actor=actor,
            resource_type="network",
            resource_id=network.id,
            resource_label=network.name,
            icon="network",
            context={"subnet": network.subnet, "internal": network.internal},
            request=request,
        )
        return network

    async def _provision(self, network: Network) -> Network:
        """Create the Docker network and record its identity."""
        namespace = self.settings.docker_label_namespace
        labels = {
            f"{namespace}.managed": "true",
            f"{namespace}.network.id": str(network.id),
            **{str(k): str(v) for k, v in (network.labels or {}).items()},
        }
        docker_name = network.docker_name or f"cyberforge-{network.name}"[:63]

        existing = await self.docker.get_network(docker_name)
        if existing is not None:
            network.docker_network_id = existing.id
            network.docker_name = docker_name
            network.last_synced_at = utcnow()
            await self.session.flush()
            return network

        created = await self.docker.create_network(
            NetworkSpec(
                name=docker_name,
                driver=network.driver,
                subnet=network.subnet,
                gateway=network.gateway,
                ip_range=network.ip_range,
                internal=network.internal,
                attachable=network.attachable,
                enable_ipv6=network.enable_ipv6,
                labels=labels,
                options={str(k): str(v) for k, v in (network.options or {}).items()},
            )
        )
        network.docker_network_id = created.id
        network.docker_name = docker_name
        network.subnet = network.subnet or created.subnet
        network.gateway = network.gateway or created.gateway
        network.last_synced_at = utcnow()
        await self.session.flush()
        return network

    async def provision(
        self, network: Network, *, actor: User, request: RequestContext | None = None
    ) -> Network:
        if network.docker_network_id:
            raise ConflictError(f"Network '{network.name}' is already provisioned")
        return await self._provision(network)

    # ---------------------------------------------------------------- update
    async def update(
        self,
        network: Network,
        payload: NetworkUpdate,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Network:
        data = payload.model_dump(exclude_unset=True)
        for field, value in data.items():
            setattr(network, field, value)
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.NETWORK_UPDATED,
            verb="updated a network",
            summary=f"{actor.display_name} updated network '{network.name}'",
            actor=actor,
            resource_type="network",
            resource_id=network.id,
            resource_label=network.name,
            icon="network",
            request=request,
        )
        return network

    # ---------------------------------------------------------------- delete
    async def delete(
        self,
        network: Network,
        *,
        actor: User,
        force: bool = False,
        request: RequestContext | None = None,
    ) -> None:
        """Remove a network, refusing while containers are still attached."""
        if network.docker_network_id and self.docker.available:
            info = await self.docker.get_network(network.docker_network_id)
            if info is not None and info.containers and not force:
                names = ", ".join(str(c.get("name")) for c in info.containers[:5])
                raise ConflictError(
                    f"Network '{network.name}' still has {len(info.containers)} attached "
                    f"container(s): {names}. Stop them first, or pass force=true."
                )
            try:
                await self.docker.remove_network(network.docker_network_id)
            except Exception as exc:  # noqa: BLE001 — best effort
                logger.warning("docker_network_remove_failed", network=network.name, error=str(exc))

        name = network.name
        await self.repo.delete(network)
        await self.events.emit(
            action=AuditAction.NETWORK_DELETED,
            verb="deleted a network",
            summary=f"{actor.display_name} deleted network '{name}'",
            actor=actor,
            resource_type="network",
            resource_id=network.id,
            resource_label=name,
            icon="network",
            severity="warning",
            request=request,
        )

    # -------------------------------------------------------------- firewall
    def _enforcement_for(self, network: Network) -> str:
        return ENFORCEMENT_DOCKER if network.internal else ENFORCEMENT_ADVISORY

    async def list_rules(self, network_id: uuid.UUID) -> list[FirewallRule]:
        return await self.rules.list_for_network(network_id)

    async def add_rule(
        self,
        network: Network,
        payload: FirewallRuleCreate,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> FirewallRule:
        rule = FirewallRule(
            network_id=network.id,
            name=payload.name,
            description=payload.description,
            direction=payload.direction.value,
            action=payload.action.value,
            protocol=payload.protocol.value,
            source_cidr=payload.source_cidr,
            destination_cidr=payload.destination_cidr,
            port_range=payload.port_range,
            priority=payload.priority,
            enabled=payload.enabled,
            enforcement=self._enforcement_for(network),
        )
        self.session.add(rule)
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.FIREWALL_RULE_CHANGED,
            verb="added a firewall rule to",
            summary=f"{actor.display_name} added firewall rule '{rule.name}' to '{network.name}'",
            actor=actor,
            resource_type="network",
            resource_id=network.id,
            resource_label=network.name,
            icon="shield",
            context={"rule": rule.name, "action": rule.action, "enforcement": rule.enforcement},
            request=request,
        )
        return rule

    async def update_rule(
        self, network: Network, rule_id: uuid.UUID, payload: FirewallRuleUpdate, *, actor: User
    ) -> FirewallRule:
        rule = await self.rules.get(rule_id)
        if rule is None or rule.network_id != network.id:
            raise NotFoundError("Firewall rule", rule_id)

        data = payload.model_dump(exclude_unset=True)
        for field, value in data.items():
            setattr(rule, field, value.value if hasattr(value, "value") else value)
        await self.session.flush()
        return rule

    async def delete_rule(self, network: Network, rule_id: uuid.UUID) -> None:
        rule = await self.rules.get(rule_id)
        if rule is None or rule.network_id != network.id:
            raise NotFoundError("Firewall rule", rule_id)
        await self.rules.delete(rule, hard=True)

    async def effective_ruleset(self, network: Network) -> list[dict[str, Any]]:
        """Render the ordered, evaluated ruleset for a network.

        Rules are sorted by priority and annotated with whether they are
        actually enforced, so the UI never implies a guarantee that is not
        being made.
        """
        rules = await self.rules.list_for_network(network.id)
        return [
            {
                "priority": rule.priority,
                "name": rule.name,
                "direction": rule.direction,
                "action": rule.action,
                "protocol": rule.protocol,
                "source": rule.source_cidr or "any",
                "destination": rule.destination_cidr or "any",
                "ports": rule.port_range
                or ("n/a" if rule.protocol == FirewallProtocol.ICMP.value else "any"),
                "enabled": rule.enabled,
                "enforcement": rule.enforcement,
                "enforced": rule.enforcement == ENFORCEMENT_DOCKER and rule.enabled,
            }
            for rule in sorted(rules, key=lambda r: (r.priority, r.created_at))
        ]

    # -------------------------------------------------------------- topology
    async def topology(self, *, lab_id: uuid.UUID | None = None) -> dict[str, Any]:
        """Build the graph rendered by the network visualisation view.

        Combines the database's declared networks with the engine's observed
        attachments, so a network that exists only in one place is still shown
        (and visibly so).
        """
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        seen_nodes: set[str] = set()

        def add_node(node: dict[str, Any]) -> None:
            if node["id"] not in seen_nodes:
                seen_nodes.add(node["id"])
                nodes.append(node)

        add_node(
            {
                "id": "host",
                "label": "Host",
                "kind": "host",
                "status": "up",
                "detail": {"description": "The machine running CyberForge"},
            }
        )

        networks = (
            await self.repo.list_for_lab(lab_id)
            if lab_id is not None
            else await self.repo.list_all()
        )
        for network in networks:
            node_id = f"network:{network.id}"
            add_node(
                {
                    "id": node_id,
                    "label": network.name,
                    "kind": "network",
                    "status": "provisioned" if network.docker_network_id else "declared",
                    "detail": {
                        "driver": network.driver,
                        "subnet": network.subnet,
                        "gateway": network.gateway,
                        "internal": network.internal,
                        "isolation": network.isolation_level,
                        "lab_id": str(network.lab_id) if network.lab_id else None,
                    },
                }
            )
            # Only routed networks have a path to the host.
            if not network.internal:
                edges.append(
                    {"source": "host", "target": node_id, "label": "routed", "kind": "route"}
                )

            if not network.docker_network_id or not self.docker.available:
                continue

            info = await self.docker.get_network(network.docker_network_id)
            if info is None:
                continue
            for container in info.containers:
                container_id = str(container.get("id", ""))
                if not container_id:
                    continue
                container_node = f"container:{container_id[:12]}"
                add_node(
                    {
                        "id": container_node,
                        "label": str(container.get("name") or container_id[:12]),
                        "kind": "container",
                        "status": "running",
                        "detail": {
                            "ipv4_address": container.get("ipv4_address"),
                            "mac_address": container.get("mac_address"),
                        },
                    }
                )
                edges.append(
                    {
                        "source": container_node,
                        "target": node_id,
                        "label": str(container.get("ipv4_address") or ""),
                        "kind": "attachment",
                    }
                )

        return {
            "nodes": nodes,
            "edges": edges,
            "generated_at": utcnow(),
            "docker_available": self.docker.available,
        }

    # ------------------------------------------------------------- serialise
    @staticmethod
    def to_dict(network: Network) -> dict[str, Any]:
        return {
            "id": str(network.id),
            "name": network.name,
            "description": network.description,
            "driver": network.driver,
            "scope": network.scope,
            "subnet": network.subnet,
            "gateway": network.gateway,
            "ip_range": network.ip_range,
            "internal": network.internal,
            "attachable": network.attachable,
            "enable_ipv6": network.enable_ipv6,
            "isolation_level": network.isolation_level,
            "docker_network_id": network.docker_network_id,
            "docker_name": network.docker_name,
            "is_provisioned": network.is_provisioned,
            "lab_id": str(network.lab_id) if network.lab_id else None,
            "labels": network.labels,
            "last_synced_at": network.last_synced_at,
            "created_at": network.created_at,
            "updated_at": network.updated_at,
        }

    @staticmethod
    def rule_to_dict(rule: FirewallRule) -> dict[str, Any]:
        return {
            "id": str(rule.id),
            "network_id": str(rule.network_id),
            "name": rule.name,
            "description": rule.description,
            "direction": rule.direction,
            "action": rule.action,
            "protocol": rule.protocol,
            "source_cidr": rule.source_cidr,
            "destination_cidr": rule.destination_cidr,
            "port_range": rule.port_range,
            "priority": rule.priority,
            "enabled": rule.enabled,
            "enforcement": rule.enforcement,
            "created_at": rule.created_at,
        }


def now() -> datetime:
    return utcnow()
