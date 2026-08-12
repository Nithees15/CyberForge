# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Time-boxed exposure of a lab service to the host.

Isolation is the default and ADR-0033 exists to keep it that way. This is the
sanctioned way to make one service reachable, on purpose, with a record of who
decided so and when it stops (ADR-0063).

**The backend never joins a lab network.** Attaching it to reach a service is
*symmetric*: it would give every container on that network a route back to the
CyberForge API, which binds `0.0.0.0`. Lab containers are intentionally
vulnerable and frequently attacker-controlled. Publishing a port on a dedicated
routed network is the mechanism the platform already validates and audits.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    Base,
    TimestampMixin,
    TimestampTZ,
    UUIDPrimaryKeyMixin,
)


class Exposure(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """One published port, and its expiry."""

    __tablename__ = "exposures"
    __table_args__ = (
        sa.Index("ix_exposures_active", "status", "expires_at"),
        sa.Index("ix_exposures_lab", "lab_id"),
        sa.CheckConstraint("host_port > 0", name="exposure_port_positive"),
    )

    lab_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="CASCADE"), nullable=False
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("lab_services.id", ondelete="CASCADE"), nullable=False, index=True
    )
    service_name: Mapped[str] = mapped_column(sa.String(120), nullable=False)

    host_port: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    container_port: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    #: The dedicated routed network created for this exposure. Never the main
    #: `cyberforge` network, which carries Postgres, Redis and MinIO.
    network_name: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)

    #: active | expired | revoked | failed
    status: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="active", server_default="active", index=True
    )
    #: Required, not optional. An exposure with no stated reason is one nobody
    #: can review later.
    reason: Mapped[str] = mapped_column(sa.String(500), nullable=False)
    #: Always set. An exposure with no expiry is a permanently open port that
    #: someone will forget about.
    expires_at: Mapped[datetime] = mapped_column(TimestampTZ, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    revoked_reason: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)

    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    @property
    def url(self) -> str:
        return f"http://localhost:{self.host_port}"
