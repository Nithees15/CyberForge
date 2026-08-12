# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""System, resource-monitoring and dashboard schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field

from app.schemas.common import SchemaBase, StrictSchemaBase


class CpuMetrics(SchemaBase):
    percent: float = Field(description="Aggregate utilisation across all cores, 0–100.")
    count_physical: int = 0
    count_logical: int = 0
    per_core_percent: list[float] = Field(default_factory=list)
    load_average: list[float] | None = Field(
        default=None, description="1/5/15-minute load average. Null on platforms without it."
    )
    frequency_mhz: float | None = None
    #: True for the first sample after boot, where percent is a since-boot
    #: average rather than an interval measurement (ADR-0009).
    warming_up: bool = False


class MemoryMetrics(SchemaBase):
    total_bytes: int = 0
    available_bytes: int = 0
    used_bytes: int = 0
    free_bytes: int = 0
    percent: float = 0.0
    swap_total_bytes: int = 0
    swap_used_bytes: int = 0
    swap_percent: float = 0.0


class DiskMetrics(SchemaBase):
    path: str
    device: str | None = None
    filesystem: str | None = None
    total_bytes: int = 0
    used_bytes: int = 0
    free_bytes: int = 0
    percent: float = 0.0


class DiskIOMetrics(SchemaBase):
    read_bytes: int = 0
    write_bytes: int = 0
    read_count: int = 0
    write_count: int = 0


class NetworkIOMetrics(SchemaBase):
    bytes_sent: int = 0
    bytes_received: int = 0
    packets_sent: int = 0
    packets_received: int = 0
    errors_in: int = 0
    errors_out: int = 0


class ProcessMetrics(SchemaBase):
    """Footprint of the CyberForge backend process itself.

    Surfaced because "keep idle memory low" is an explicit product requirement —
    it is measurable from the dashboard rather than a claim in the docs.
    """

    pid: int = 0
    rss_bytes: int = 0
    vms_bytes: int = 0
    cpu_percent: float = 0.0
    threads: int = 0
    open_files: int | None = None
    uptime_seconds: float = 0.0


class DockerResourceMetrics(SchemaBase):
    available: bool = False
    containers_running: int = 0
    containers_paused: int = 0
    containers_stopped: int = 0
    containers_total: int = 0
    images: int = 0
    volumes: int = 0
    networks: int = 0
    error: str | None = None


class ResourceSnapshot(SchemaBase):
    """A complete host-resource reading."""

    captured_at: datetime
    cached: bool = Field(default=False, description="True when served from the short-TTL cache.")
    hostname: str | None = None
    platform: str | None = None
    boot_time: datetime | None = None
    cpu: CpuMetrics
    memory: MemoryMetrics
    disks: list[DiskMetrics] = Field(default_factory=list)
    disk_io: DiskIOMetrics | None = None
    network_io: NetworkIOMetrics | None = None
    process: ProcessMetrics
    docker: DockerResourceMetrics


class ResourceHistoryPoint(SchemaBase):
    captured_at: datetime
    cpu_percent: float
    memory_percent: float
    memory_used_bytes: int
    disk_percent: float
    containers_running: int
    labs_running: int


class ResourceHistoryResponse(SchemaBase):
    points: list[ResourceHistoryPoint] = Field(default_factory=list)
    enabled: bool = Field(
        description="False when CYBERFORGE_RESOURCE_HISTORY_ENABLED is off (the default)."
    )
    interval_seconds: int
    retention_hours: int


class ResourceAvailability(SchemaBase):
    """Headroom calculation used to decide whether a lab can be started."""

    cpu_cores_available: float
    memory_available_mb: int
    disk_available_mb: int
    can_start_lab: bool
    reason: str | None = None
    #: Total budget already committed by running labs.
    allocated_memory_mb: int = 0
    allocated_cpu_cores: float = 0.0


# ---------------------------------------------------------------- dashboard


class ServiceStatus(SchemaBase):
    name: str
    status: str = Field(description="'up' | 'down' | 'degraded' | 'disabled'")
    detail: str | None = None
    version: str | None = None
    latency_ms: float | None = None


class ActivityItem(SchemaBase):
    id: str
    verb: str
    summary: str
    actor_label: str | None = None
    object_type: str | None = None
    object_id: str | None = None
    object_label: str | None = None
    icon: str | None = None
    severity: str = "info"
    created_at: datetime


class DashboardSummary(SchemaBase):
    """Everything the dashboard needs, in one request.

    Deliberately a single aggregate endpoint: six parallel requests on page load
    would cost more than the one query batch this performs.
    """

    generated_at: datetime
    labs: dict[str, int] = Field(description="Lab counts keyed by status.")
    labs_total: int = 0
    containers: dict[str, int] = Field(default_factory=dict)
    networks_total: int = 0
    snapshots_total: int = 0
    snapshots_size_bytes: int = 0
    storage_bytes: int = 0
    users_total: int = 0
    plugins_active: int = 0
    unread_notifications: int = 0
    resources: ResourceSnapshot
    services: list[ServiceStatus] = Field(default_factory=list)
    recent_activity: list[ActivityItem] = Field(default_factory=list)
    availability: ResourceAvailability


class SystemInfoResponse(SchemaBase):
    project_name: str
    version: str
    environment: str
    api_version: str
    started_at: datetime
    uptime_seconds: float
    python_version: str
    platform: str
    hostname: str | None = None
    features: dict[str, bool] = Field(
        description="Capability flags the frontend uses to show or hide whole sections."
    )


class SystemSettingResponse(SchemaBase):
    key: str
    value: dict[str, Any]
    description: str | None = None
    category: str
    is_public: bool
    updated_at: datetime


class SystemSettingUpdate(StrictSchemaBase):
    value: dict[str, Any]
    description: str | None = Field(default=None, max_length=500)


class UpdateInfo(SchemaBase):
    """Update availability.

    v1 never contacts a remote server (this is a local-first platform), so this
    always reports the installed version with ``check_performed=false``. The
    shape exists so an opt-in update check can be added without an API change.
    """

    current_version: str
    latest_version: str | None = None
    update_available: bool = False
    check_performed: bool = False
    checked_at: datetime | None = None
    notes: str | None = None


class NotificationResponse(SchemaBase):
    id: str
    level: str
    category: str
    title: str
    body: str | None = None
    action_url: str | None = None
    action_label: str | None = None
    read_at: datetime | None = None
    is_read: bool = False
    occurrences: int = 1
    created_at: datetime


class NotificationCreate(StrictSchemaBase):
    title: str = Field(min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=5000)
    level: str = Field(default="info", pattern="^(info|success|warning|error|critical)$")
    category: str = Field(
        default="system", pattern="^(system|lab|security|resource|plugin|update)$"
    )
    user_id: str | None = Field(default=None, description="Omit to broadcast to all users.")
    action_url: str | None = Field(default=None, max_length=500)
    action_label: str | None = Field(default=None, max_length=80)


class AuditLogResponse(SchemaBase):
    id: str
    actor_id: str | None = None
    actor_username: str | None = None
    actor_role: str | None = None
    action: str
    result: str
    resource_type: str | None = None
    resource_id: str | None = None
    resource_label: str | None = None
    message: str | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class AuditStatsResponse(SchemaBase):
    total_last_24h: int
    failures_last_24h: int
    denied_last_24h: int
    top_actions: list[dict[str, Any]] = Field(default_factory=list)
