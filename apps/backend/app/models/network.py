# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Virtual network and firewall models.

A CyberForge :class:`Network` maps 1:1 onto a Docker network carrying CyberForge
labels (ADR-0024). Firewall rules are stored declaratively; v1 enforces
isolation through Docker's own ``internal`` flag and network segmentation rather
than host ``iptables``, which is not portable to Docker Desktop.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    JSONVariant,
    MetadataMixin,
    SoftDeleteMixin,
    TimestampMixin,
    TimestampTZ,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import FirewallAction, FirewallDirection, FirewallProtocol, NetworkDriver

if TYPE_CHECKING:
    from app.models.lab import Lab


class Network(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """A managed virtual network."""

    __tablename__ = "networks"
    __table_args__ = (
        sa.Index("ix_networks_lab_driver", "lab_id", "driver"),
        sa.UniqueConstraint("name", name="network_name"),
    )

    name: Mapped[str] = mapped_column(sa.String(160), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)

    driver: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default=NetworkDriver.BRIDGE.value, index=True
    )
    scope: Mapped[str] = mapped_column(sa.String(16), nullable=False, default="local")

    #: CIDR block, validated as an IPv4/IPv6 network at the schema boundary.
    subnet: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    gateway: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    ip_range: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    aux_addresses: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    #: An internal network has no route to the host or the internet. This is the
    #: primary isolation mechanism for malware and offensive-tooling labs.
    internal: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true(), index=True
    )
    attachable: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true()
    )
    enable_ipv6: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )
    ingress: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )

    #: Set once the network exists in the Docker engine.
    docker_network_id: Mapped[str | None] = mapped_column(sa.String(64), nullable=True, index=True)
    docker_name: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)

    labels: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    options: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    #: ``None`` for a shared network not owned by any single lab.
    lab_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="CASCADE"), nullable=True, index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    lab: Mapped[Lab | None] = relationship(back_populates="networks")
    firewall_rules: Mapped[list[FirewallRule]] = relationship(
        back_populates="network",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="FirewallRule.priority",
    )

    @property
    def is_provisioned(self) -> bool:
        return self.docker_network_id is not None

    @property
    def isolation_level(self) -> str:
        """Plain-language summary shown in the network topology view."""
        if self.driver == NetworkDriver.NONE.value:
            return "none"
        if self.internal:
            return "isolated"
        return "routed"


class FirewallRule(Base, UUIDPrimaryKeyMixin, TimestampMixin, MetadataMixin):
    """A declarative firewall rule attached to a network.

    ``enforcement`` records how the rule is actually applied. In v1 the only
    values are ``docker_internal`` (real, enforced by network segmentation) and
    ``advisory`` (persisted and displayed, not enforced at the packet level).
    Being explicit here avoids implying a guarantee the platform does not make.
    """

    __tablename__ = "firewall_rules"
    __table_args__ = (
        sa.Index("ix_firewall_rules_network_priority", "network_id", "priority"),
        sa.CheckConstraint("priority >= 0", name="priority_non_negative"),
    )

    network_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("networks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(sa.String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)

    direction: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default=FirewallDirection.INGRESS.value
    )
    action: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default=FirewallAction.ALLOW.value
    )
    protocol: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default=FirewallProtocol.ANY.value
    )

    source_cidr: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    destination_cidr: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    #: ``"80"``, ``"8000-9000"`` or ``None`` for all ports.
    port_range: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)

    priority: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=100, server_default="100"
    )
    enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=True, server_default=sa.true()
    )
    enforcement: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, default="advisory", server_default="advisory"
    )

    network: Mapped[Network] = relationship(back_populates="firewall_rules")
