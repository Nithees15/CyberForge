# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Lab domain models: labs, their services, templates, tags, favourites, snapshots.

A **Lab** is the unit of work in CyberForge: a named, versioned definition of a
set of containers (``LabService``) attached to one or more networks, together
with its lifecycle state and resource budget.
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
from app.models.enums import (
    LabCategory,
    LabDifficulty,
    LabStatus,
    LabVisibility,
    RestartPolicy,
    ServiceState,
    SnapshotKind,
    SnapshotStatus,
)

if TYPE_CHECKING:
    from app.models.network import Network
    from app.models.report import Report
    from app.models.user import User


# --------------------------------------------------------------------- tagging

lab_tags = sa.Table(
    "lab_tags",
    Base.metadata,
    sa.Column("lab_id", sa.ForeignKey("labs.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("tag_id", sa.ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("created_at", TimestampTZ, nullable=False, server_default=sa.func.now()),
)


class Tag(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """A free-form label. Shared across labs so tag clouds and filters are cheap."""

    __tablename__ = "tags"

    name: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True, index=True)
    color: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default="#64748b", server_default="#64748b"
    )
    description: Mapped[str | None] = mapped_column(sa.String(300), nullable=True)

    labs: Mapped[list[Lab]] = relationship(secondary=lab_tags, back_populates="tags", lazy="noload")


class LabFavorite(Base, TimestampMixin):
    """Per-user favourite. A composite PK enforces one row per (user, lab)."""

    __tablename__ = "lab_favorites"

    user_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    lab_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="CASCADE"), primary_key=True
    )

    user: Mapped[User] = relationship(back_populates="favorites")
    lab: Mapped[Lab] = relationship(back_populates="favorites")


# ------------------------------------------------------------------- templates


class LabTemplate(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """A reusable lab blueprint.

    ``spec`` holds the same JSON document that ``POST /labs`` accepts, so
    instantiating a template is a pure data operation with no special-casing.
    Built-in templates ship with the platform; plugins may contribute more
    (``PluginCapability.LAB_TEMPLATE``).
    """

    __tablename__ = "lab_templates"
    __table_args__ = (sa.Index("ix_lab_templates_category_difficulty", "category", "difficulty"),)

    slug: Mapped[str] = mapped_column(sa.String(160), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    summary: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    category: Mapped[str] = mapped_column(
        sa.String(48), nullable=False, default=LabCategory.GENERAL.value, index=True
    )
    difficulty: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default=LabDifficulty.BEGINNER.value, index=True
    )

    icon: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    version: Mapped[str] = mapped_column(sa.String(32), nullable=False, default="1.0.0")
    author: Mapped[str | None] = mapped_column(sa.String(160), nullable=True)

    #: Full lab definition (services, networks, resource budget).
    spec: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    estimated_memory_mb: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    estimated_duration_minutes: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    #: Free-form labels for discovery: ``["web", "sqli", "owasp-top-10"]``.
    #:
    #: A plain JSON array rather than the ``Tag`` relationship labs use. Template
    #: tags are authored with the template and never edited independently, so a
    #: join table would add a write path and a cascade for no benefit.
    tags: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )

    #: MITRE ATT&CK technique ids this lab exercises: ``["T1190", "T1558.003"]``.
    #:
    #: Ids only, never titles. Technique *names* are revised between ATT&CK
    #: versions while ids are stable, so storing the name would guarantee drift
    #: against any external index that links to the same technique.
    attack: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )

    is_builtin: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false(), index=True
    )
    #: Slug of the plugin that contributed this template, when applicable.
    source_plugin: Mapped[str | None] = mapped_column(sa.String(160), nullable=True, index=True)
    usage_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )

    labs: Mapped[list[Lab]] = relationship(back_populates="template", lazy="noload")


# ------------------------------------------------------------------------ labs


class Lab(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """A cybersecurity laboratory environment."""

    __tablename__ = "labs"
    __table_args__ = (
        sa.Index("ix_labs_owner_status", "owner_id", "status"),
        sa.Index("ix_labs_status_deleted", "status", "deleted_at"),
        sa.Index("ix_labs_category_difficulty", "category", "difficulty"),
        sa.CheckConstraint(
            "memory_limit_mb IS NULL OR memory_limit_mb > 0", name="memory_limit_positive"
        ),
        sa.CheckConstraint("cpu_limit IS NULL OR cpu_limit > 0", name="cpu_limit_positive"),
    )

    slug: Mapped[str] = mapped_column(sa.String(160), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    #: Learner-facing brief rendered as Markdown in the lab detail page.
    objective: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    status: Mapped[str] = mapped_column(
        sa.String(24),
        nullable=False,
        default=LabStatus.DRAFT.value,
        server_default=LabStatus.DRAFT.value,
        index=True,
    )
    #: Human-readable explanation for the current status, notably for ERROR.
    status_message: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)

    category: Mapped[str] = mapped_column(
        sa.String(48), nullable=False, default=LabCategory.GENERAL.value, index=True
    )
    difficulty: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default=LabDifficulty.BEGINNER.value, index=True
    )
    visibility: Mapped[str] = mapped_column(
        sa.String(16), nullable=False, default=LabVisibility.PRIVATE.value, index=True
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("lab_templates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    #: Set when this lab was produced by cloning another.
    cloned_from_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="SET NULL"), nullable=True
    )

    # -- resource budget ----------------------------------------------------
    cpu_limit: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    """Fractional CPU cores across all services (e.g. 1.5)."""

    memory_limit_mb: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    disk_limit_mb: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    #: Auto-sleep after this many minutes of inactivity. ``None`` disables it.
    auto_sleep_minutes: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    # -- lifecycle timestamps ------------------------------------------------
    started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    stopped_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    slept_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    last_activity_at: Mapped[datetime | None] = mapped_column(
        TimestampTZ, nullable=True, index=True
    )
    total_runtime_seconds: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )

    #: Optimistic-concurrency counter, bumped on every definition change.
    revision: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=1, server_default="1")

    #: Arbitrary lab-level configuration (env defaults, flags, scoring rules).
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    #: Declarative network definitions, keyed by the local name services refer
    #: to. Without this, every auto-created lab network was forced to
    #: ``internal: true``, where published host ports are *silently unreachable*
    #: — the API accepted a port mapping, the lab reported ``running``, and
    #: nothing worked. Declaring a network as routed is what makes ports usable.
    #:
    #: ``[{"name": "labnet", "internal": false, "subnet": "172.28.0.0/24"}]``
    networks_spec: Mapped[list[dict[str, Any]]] = mapped_column(
        "networks_spec", JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )

    #: Set when the lab emulates an engagement target, so a finding can point at
    #: the environment that reproduces it.
    engagement_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("engagements.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # ---------------------------------------------------------- relationships
    owner: Mapped[User] = relationship(
        back_populates="labs", foreign_keys=[owner_id], lazy="joined"
    )
    template: Mapped[LabTemplate | None] = relationship(back_populates="labs", lazy="noload")
    services: Mapped[list[LabService]] = relationship(
        back_populates="lab",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="LabService.position",
    )
    snapshots: Mapped[list[Snapshot]] = relationship(
        back_populates="lab", cascade="all, delete-orphan", lazy="noload"
    )
    networks: Mapped[list[Network]] = relationship(back_populates="lab", lazy="noload")
    tags: Mapped[list[Tag]] = relationship(
        secondary=lab_tags, back_populates="labs", lazy="selectin"
    )
    favorites: Mapped[list[LabFavorite]] = relationship(
        back_populates="lab", cascade="all, delete-orphan", lazy="noload"
    )
    reports: Mapped[list[Report]] = relationship(back_populates="lab", lazy="noload")

    # ------------------------------------------------------------- behaviour
    @property
    def status_enum(self) -> LabStatus:
        try:
            return LabStatus(self.status)
        except ValueError:
            return LabStatus.ERROR

    @property
    def is_active(self) -> bool:
        """True when the lab holds runtime resources (containers exist)."""
        return self.status_enum in {LabStatus.RUNNING, LabStatus.SLEEPING, LabStatus.PROVISIONING}

    @property
    def is_archived(self) -> bool:
        return self.status_enum is LabStatus.ARCHIVED

    @property
    def service_count(self) -> int:
        return len(self.services)


class LabService(Base, UUIDPrimaryKeyMixin, TimestampMixin, MetadataMixin):
    """One container within a lab.

    This is the declarative *desired state*; ``container_id`` and ``state`` hold
    the last observed *actual state* reconciled from the Docker engine.
    """

    __tablename__ = "lab_services"
    __table_args__ = (
        sa.UniqueConstraint("lab_id", "name", name="lab_service_name"),
        sa.Index("ix_lab_services_container", "container_id"),
    )

    lab_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)

    image: Mapped[str] = mapped_column(sa.String(400), nullable=False)
    command: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)
    entrypoint: Mapped[str | None] = mapped_column(sa.String(1000), nullable=True)
    working_dir: Mapped[str | None] = mapped_column(sa.String(400), nullable=True)
    user: Mapped[str | None] = mapped_column(sa.String(120), nullable=True)

    environment: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    #: ``[{"container": 80, "host": 8080, "protocol": "tcp"}]``
    ports: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    #: ``[{"source": "vol", "target": "/data", "mode": "rw", "type": "volume"}]``
    volumes: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    #: Names of networks (CyberForge network names) this service attaches to.
    networks: Mapped[list[str]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=sa.text("'[]'")
    )
    capabilities: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )
    """``{"add": ["NET_ADMIN"], "drop": ["ALL"], "privileged": false}``"""

    healthcheck: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    cpu_limit: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    memory_limit_mb: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    restart_policy: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default=RestartPolicy.UNLESS_STOPPED.value
    )
    #: Boot order within the lab; also the display order in the UI.
    position: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")

    #: True for the container the user is expected to work from.
    is_entrypoint: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, default=False, server_default=sa.false()
    )

    # -- observed state -------------------------------------------------------
    container_id: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    container_name: Mapped[str | None] = mapped_column(sa.String(200), nullable=True)
    state: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default=ServiceState.PENDING.value
    )
    health: Mapped[str | None] = mapped_column(sa.String(24), nullable=True)
    last_started_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    last_exit_code: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)

    lab: Mapped[Lab] = relationship(back_populates="services")


# ------------------------------------------------------------------- snapshots


class Snapshot(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, MetadataMixin):
    """A point-in-time capture of a lab.

    ``manifest`` records exactly what was captured (service definitions, image
    digests, volume archives) so a restore is reproducible even if the lab
    definition has since changed.
    """

    __tablename__ = "snapshots"
    __table_args__ = (
        sa.Index("ix_snapshots_lab_created", "lab_id", "created_at"),
        sa.UniqueConstraint("lab_id", "name", name="snapshot_name_per_lab"),
    )

    lab_id: Mapped[uuid.UUID] = mapped_column(
        sa.ForeignKey("labs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(sa.String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    kind: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default=SnapshotKind.MANUAL.value, index=True
    )
    status: Mapped[str] = mapped_column(
        sa.String(24), nullable=False, default=SnapshotStatus.PENDING.value, index=True
    )
    status_message: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)

    #: Lab status at capture time, so a restore can put it back the way it was.
    lab_status_at_capture: Mapped[str | None] = mapped_column(sa.String(24), nullable=True)

    size_bytes: Mapped[int] = mapped_column(
        sa.BigInteger, nullable=False, default=0, server_default="0"
    )
    storage_key: Mapped[str | None] = mapped_column(sa.String(500), nullable=True)
    checksum: Mapped[str | None] = mapped_column(sa.String(128), nullable=True)

    manifest: Mapped[dict[str, Any]] = mapped_column(
        JSONVariant, nullable=False, default=dict, server_default=sa.text("'{}'")
    )

    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    restored_at: Mapped[datetime | None] = mapped_column(TimestampTZ, nullable=True)
    restore_count: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, default=0, server_default="0"
    )

    lab: Mapped[Lab] = relationship(back_populates="snapshots")
