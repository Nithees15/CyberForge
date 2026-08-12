# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Container, image and volume schemas.

These describe the *Docker engine's* view rather than CyberForge database rows —
containers are owned by Docker, and CyberForge reads through to it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from app.schemas.common import SchemaBase, StrictSchemaBase


class ContainerPort(SchemaBase):
    container_port: int
    host_port: int | None = None
    protocol: str = "tcp"
    host_ip: str | None = None


class ContainerMount(SchemaBase):
    source: str
    destination: str
    mode: str = "rw"
    type: str = "volume"
    rw: bool = True


class ContainerSummary(SchemaBase):
    id: str
    short_id: str
    name: str
    image: str
    image_id: str | None = None
    state: str
    status: str = Field(description="Human-readable status line from the engine.")
    health: str | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    networks: list[str] = Field(default_factory=list)
    ports: list[ContainerPort] = Field(default_factory=list)
    #: Set when the container belongs to a CyberForge lab.
    lab_id: str | None = None
    lab_name: str | None = None
    service_name: str | None = None
    managed: bool = Field(default=False, description="True when CyberForge created this container.")


class ContainerDetail(ContainerSummary):
    command: str | None = None
    entrypoint: str | None = None
    working_dir: str | None = None
    user: str | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    mounts: list[ContainerMount] = Field(default_factory=list)
    restart_policy: str | None = None
    restart_count: int = 0
    exit_code: int | None = None
    platform: str | None = None
    resource_limits: dict[str, Any] = Field(default_factory=dict)
    network_settings: dict[str, Any] = Field(default_factory=dict)


class ContainerStats(SchemaBase):
    """A single point-in-time resource reading for one container."""

    container_id: str
    name: str
    cpu_percent: float = 0.0
    memory_usage_bytes: int = 0
    memory_limit_bytes: int = 0
    memory_percent: float = 0.0
    network_rx_bytes: int = 0
    network_tx_bytes: int = 0
    block_read_bytes: int = 0
    block_write_bytes: int = 0
    pids: int = 0
    sampled_at: datetime


class ContainerLogsResponse(SchemaBase):
    container_id: str
    lines: list[str] = Field(default_factory=list)
    truncated: bool = False
    #: Echoes the request so the client can build a "load more" control.
    tail: int
    since: datetime | None = None


class ContainerActionRequest(StrictSchemaBase):
    timeout_seconds: int = Field(default=10, ge=0, le=300)
    force: bool = False


class ContainerExecRequest(StrictSchemaBase):
    """Non-interactive command execution (ADR-0023).

    Interactive TTY streaming is deliberately *not* implemented in v1; the
    WebSocket contract is documented but unbuilt rather than half-built.
    """

    command: list[str] = Field(min_length=1, max_length=64)
    working_dir: str | None = Field(default=None, max_length=400)
    user: str | None = Field(default=None, max_length=120)
    timeout_seconds: int = Field(default=30, ge=1, le=300)
    environment: dict[str, str] = Field(default_factory=dict)

    @field_validator("command")
    @classmethod
    def _non_empty_args(cls, value: list[str]) -> list[str]:
        if not value or not value[0].strip():
            raise ValueError("The first element of 'command' must be a non-empty executable name")
        return value


class ContainerExecResponse(SchemaBase):
    container_id: str
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    truncated: bool = False


class ImageSummary(SchemaBase):
    id: str
    short_id: str
    tags: list[str] = Field(default_factory=list)
    size_bytes: int = 0
    created_at: datetime | None = None
    architecture: str | None = None
    os: str | None = None
    in_use: bool = False
    labels: dict[str, str] = Field(default_factory=dict)


class ImagePullRequest(StrictSchemaBase):
    reference: str = Field(min_length=1, max_length=400, description="e.g. 'alpine:3.20'")


class RegistrySearchResult(SchemaBase):
    name: str
    description: str | None = None
    stars: int = 0
    official: bool = False
    automated: bool = False


class RegistrySearchResponse(SchemaBase):
    """Search results, plus whether the registry could be reached.

    `reachable: false` is a normal answer, not an error. CyberForge is
    local-first and expected to run offline; the UI says "search is
    unavailable" rather than rendering a failure.
    """

    results: list[RegistrySearchResult] = Field(default_factory=list)
    reachable: bool = True


class RegistryTag(SchemaBase):
    name: str
    size_bytes: int = 0
    last_updated: datetime | None = None


class RegistryTagsResponse(SchemaBase):
    tags: list[RegistryTag] = Field(default_factory=list)
    reachable: bool = True


class VolumeSummary(SchemaBase):
    name: str
    driver: str
    mountpoint: str | None = None
    created_at: datetime | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    scope: str = "local"
    size_bytes: int | None = None
    in_use: bool = False
    managed: bool = False


class DockerInfoResponse(SchemaBase):
    """Engine status. ``available=false`` is a first-class state (ADR-0008)."""

    available: bool
    version: str | None = None
    api_version: str | None = None
    os: str | None = None
    architecture: str | None = None
    kernel_version: str | None = None
    total_memory_bytes: int | None = None
    cpus: int | None = None
    containers_total: int = 0
    containers_running: int = 0
    containers_paused: int = 0
    containers_stopped: int = 0
    images_total: int = 0
    volumes_total: int = 0
    networks_total: int = 0
    server_error: str | None = Field(
        default=None, description="Why the engine is unreachable, when it is."
    )
    checked_at: datetime


class PruneResponse(SchemaBase):
    resource: str
    deleted: list[str] = Field(default_factory=list)
    space_reclaimed_bytes: int = 0
