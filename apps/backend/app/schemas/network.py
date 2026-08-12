# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Virtual network and firewall schemas."""

from __future__ import annotations

import ipaddress
import re
from datetime import datetime
from typing import Any

from pydantic import Field, field_validator, model_validator

from app.models.enums import (
    FirewallAction,
    FirewallDirection,
    FirewallProtocol,
    NetworkDriver,
)
from app.schemas.common import SchemaBase, StrictSchemaBase

_NETWORK_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$")
_PORT_RANGE_RE = re.compile(r"^(\d{1,5})(-(\d{1,5}))?$")

#: Refuse to hand out these ranges — they are reserved or would break the host.
_RESERVED_SUBNETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("224.0.0.0/4"),
)


def validate_cidr(value: str) -> str:
    """Validate a CIDR block and reject reserved/oversized ranges."""
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError as exc:
        raise ValueError(f"'{value}' is not a valid CIDR block") from exc

    if network.version == 4:
        if network.prefixlen < 8:
            raise ValueError("Subnet is too large; use a prefix of /8 or narrower")
        if network.prefixlen > 30:
            raise ValueError("Subnet is too small; use a prefix of /30 or wider")
        for reserved in _RESERVED_SUBNETS:
            if network.overlaps(reserved):
                raise ValueError(f"Subnet {value} overlaps the reserved range {reserved}")
    return str(network)


def validate_ip(value: str) -> str:
    try:
        return str(ipaddress.ip_address(value))
    except ValueError as exc:
        raise ValueError(f"'{value}' is not a valid IP address") from exc


class NetworkBase(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)
    driver: NetworkDriver = NetworkDriver.BRIDGE
    subnet: str | None = Field(default=None, description="CIDR block, e.g. 172.28.0.0/24")
    gateway: str | None = None
    ip_range: str | None = None
    internal: bool = Field(
        default=True,
        description="Isolated from the host and internet. The safe default for lab networks.",
    )
    attachable: bool = True
    enable_ipv6: bool = False
    labels: dict[str, Any] = Field(default_factory=dict)
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        candidate = value.strip()
        if not _NETWORK_NAME_RE.match(candidate):
            raise ValueError(
                "Network name must start with a letter or digit and contain only "
                "letters, digits, '.', '-' or '_'"
            )
        return candidate

    @field_validator("subnet", "ip_range")
    @classmethod
    def _check_cidr(cls, value: str | None) -> str | None:
        return validate_cidr(value) if value else None

    @field_validator("gateway")
    @classmethod
    def _check_gateway(cls, value: str | None) -> str | None:
        return validate_ip(value) if value else None

    @model_validator(mode="after")
    def _gateway_within_subnet(self) -> NetworkBase:
        if self.subnet and self.gateway:
            network = ipaddress.ip_network(self.subnet, strict=False)
            if ipaddress.ip_address(self.gateway) not in network:
                raise ValueError(f"Gateway {self.gateway} is not inside subnet {self.subnet}")
        if self.ip_range and self.subnet:
            outer = ipaddress.ip_network(self.subnet, strict=False)
            inner = ipaddress.ip_network(self.ip_range, strict=False)
            if not inner.subnet_of(outer):  # type: ignore[arg-type]
                raise ValueError(f"IP range {self.ip_range} is not inside subnet {self.subnet}")
        return self


class NetworkCreate(NetworkBase):
    lab_id: str | None = Field(
        default=None, description="Bind to a lab, or omit for a shared network."
    )
    provision: bool = Field(
        default=True, description="Create the network in the Docker engine immediately."
    )


class NetworkUpdate(StrictSchemaBase):
    """Docker networks are largely immutable once created.

    Only CyberForge-side metadata can be edited; changing the subnet requires
    recreating the network, which the API surfaces as a separate operation
    rather than pretending an in-place update is possible.
    """

    description: str | None = Field(default=None, max_length=500)
    labels: dict[str, Any] | None = None
    attachable: bool | None = None


class NetworkResponse(SchemaBase):
    id: str
    name: str
    description: str | None = None
    driver: str
    scope: str
    subnet: str | None = None
    gateway: str | None = None
    ip_range: str | None = None
    internal: bool
    attachable: bool
    enable_ipv6: bool
    isolation_level: str
    docker_network_id: str | None = None
    docker_name: str | None = None
    is_provisioned: bool = False
    lab_id: str | None = None
    labels: dict[str, Any] = Field(default_factory=dict)
    last_synced_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class NetworkDetailResponse(NetworkResponse):
    firewall_rules: list[FirewallRuleResponse] = Field(default_factory=list)
    connected_containers: list[dict[str, Any]] = Field(default_factory=list)
    options: dict[str, Any] = Field(default_factory=dict)


# ------------------------------------------------------------------ firewall


class FirewallRuleBase(StrictSchemaBase):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)
    direction: FirewallDirection = FirewallDirection.INGRESS
    action: FirewallAction = FirewallAction.ALLOW
    protocol: FirewallProtocol = FirewallProtocol.ANY
    source_cidr: str | None = None
    destination_cidr: str | None = None
    port_range: str | None = Field(default=None, description="'80' or '8000-9000'")
    priority: int = Field(default=100, ge=0, le=65535)
    enabled: bool = True

    @field_validator("source_cidr", "destination_cidr")
    @classmethod
    def _check_cidr(cls, value: str | None) -> str | None:
        if not value:
            return None
        try:
            return str(ipaddress.ip_network(value, strict=False))
        except ValueError as exc:
            raise ValueError(f"'{value}' is not a valid CIDR block") from exc

    @field_validator("port_range")
    @classmethod
    def _check_port_range(cls, value: str | None) -> str | None:
        if not value:
            return None
        match = _PORT_RANGE_RE.match(value.strip())
        if not match:
            raise ValueError("Port range must be '<port>' or '<start>-<end>'")
        start = int(match.group(1))
        end = int(match.group(3)) if match.group(3) else start
        if not (1 <= start <= 65535 and 1 <= end <= 65535):
            raise ValueError("Ports must be between 1 and 65535")
        if end < start:
            raise ValueError("Port range end must be greater than or equal to its start")
        return f"{start}-{end}" if match.group(3) else str(start)

    @model_validator(mode="after")
    def _ports_need_a_port_protocol(self) -> FirewallRuleBase:
        if self.port_range and self.protocol in {FirewallProtocol.ICMP}:
            raise ValueError("A port range cannot be combined with the ICMP protocol")
        return self


class FirewallRuleCreate(FirewallRuleBase):
    pass


class FirewallRuleUpdate(StrictSchemaBase):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)
    direction: FirewallDirection | None = None
    action: FirewallAction | None = None
    protocol: FirewallProtocol | None = None
    source_cidr: str | None = None
    destination_cidr: str | None = None
    port_range: str | None = None
    priority: int | None = Field(default=None, ge=0, le=65535)
    enabled: bool | None = None


class FirewallRuleResponse(SchemaBase):
    id: str
    network_id: str
    name: str
    description: str | None = None
    direction: str
    action: str
    protocol: str
    source_cidr: str | None = None
    destination_cidr: str | None = None
    port_range: str | None = None
    priority: int
    enabled: bool
    enforcement: str = Field(
        description="'docker_internal' = enforced by network isolation; 'advisory' = recorded only."
    )
    created_at: datetime


# --------------------------------------------------------------- topology


class TopologyNode(SchemaBase):
    id: str
    label: str
    kind: str = Field(description="'network' | 'container' | 'lab' | 'host'")
    status: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class TopologyEdge(SchemaBase):
    source: str
    target: str
    label: str | None = None
    kind: str = "attachment"


class NetworkTopologyResponse(SchemaBase):
    """Graph data for the network visualisation view."""

    nodes: list[TopologyNode] = Field(default_factory=list)
    edges: list[TopologyEdge] = Field(default_factory=list)
    generated_at: datetime
    docker_available: bool = False


NetworkDetailResponse.model_rebuild()
