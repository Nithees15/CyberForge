# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Dashboard aggregation.

The dashboard is served by one endpoint rather than six (see
``DashboardSummary``): a page load that fires six parallel requests costs more
in round-trips, auth checks and connection churn than a single query batch.
"""

from __future__ import annotations

import platform
import sys
import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import cache_manager
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.metrics import set_container_counts, set_lab_counts
from app.db.base import utcnow
from app.db.session import check_database
from app.models.user import User
from app.repositories.audit import ActivityRepository
from app.repositories.infrastructure import (
    NetworkRepository,
    NotificationRepository,
    PluginRepository,
    StorageObjectRepository,
)
from app.repositories.lab import LabRepository, SnapshotRepository
from app.repositories.user import UserRepository
from app.services.docker import DockerAdapter, get_docker
from app.services.resource_monitor import ResourceMonitor, get_resource_monitor
from app.services.storage.service import StorageService

logger = get_logger(__name__)

_PROCESS_STARTED_AT = time.time()


class DashboardService:
    """Assembles the dashboard payload and platform health."""

    def __init__(
        self,
        session: AsyncSession,
        docker: DockerAdapter | None = None,
        monitor: ResourceMonitor | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.docker = docker or get_docker()
        self.monitor = monitor or get_resource_monitor()
        self.labs = LabRepository(session)
        self.snapshots = SnapshotRepository(session)
        self.networks = NetworkRepository(session)
        self.storage_objects = StorageObjectRepository(session)
        self.plugins = PluginRepository(session)
        self.notifications = NotificationRepository(session)
        self.activities = ActivityRepository(session)
        self.users = UserRepository(session)

    async def summary(self, *, user: User) -> dict[str, Any]:
        """Everything the dashboard renders."""
        lab_counts = await self.labs.count_by_status()
        set_lab_counts(lab_counts)

        resources = await self.monitor.sample()
        docker_data = resources.get("docker", {})
        container_counts = {
            "running": docker_data.get("containers_running", 0),
            "paused": docker_data.get("containers_paused", 0),
            "stopped": docker_data.get("containers_stopped", 0),
            "total": docker_data.get("containers_total", 0),
        }
        set_container_counts({k: v for k, v in container_counts.items() if k != "total"})

        snapshots_total = await self.snapshots.count()
        availability = await self.monitor.availability(
            allocated_memory_mb=await self._allocated_memory_mb()
        )

        return {
            "generated_at": utcnow(),
            "labs": lab_counts,
            "labs_total": sum(lab_counts.values()),
            "containers": container_counts,
            "networks_total": await self.networks.count(),
            "snapshots_total": snapshots_total,
            "snapshots_size_bytes": await self.snapshots.total_size(),
            "storage_bytes": await self.storage_objects.total_bytes(),
            "users_total": await self.users.count(),
            "plugins_active": await self.plugins.count(enabled=True),
            "unread_notifications": await self.notifications.unread_count(user.id),
            "resources": resources,
            "services": await self.service_statuses(),
            "recent_activity": [
                {
                    "id": str(activity.id),
                    "verb": activity.verb,
                    "summary": activity.summary,
                    "actor_label": activity.actor_label,
                    "object_type": activity.object_type,
                    "object_id": activity.object_id,
                    "object_label": activity.object_label,
                    "icon": activity.icon,
                    "severity": activity.severity,
                    "created_at": activity.created_at,
                }
                for activity in await self.activities.feed(limit=15)
            ],
            "availability": availability,
        }

    async def _allocated_memory_mb(self) -> int:
        """Total memory budget claimed by labs currently holding resources."""
        active = await self.labs.list_by_status(["running", "sleeping", "provisioning"], limit=200)
        total = 0
        for lab in active:
            if lab.memory_limit_mb:
                total += lab.memory_limit_mb
            else:
                total += sum(service.memory_limit_mb or 0 for service in lab.services)
        return total

    async def service_statuses(self) -> list[dict[str, Any]]:
        """Health of each infrastructure dependency, for the status strip."""
        statuses: list[dict[str, Any]] = []

        # -- database
        started = time.perf_counter()
        db_ok = await check_database()
        statuses.append(
            {
                "name": "PostgreSQL",
                "status": "up" if db_ok else "down",
                "detail": None if db_ok else "Database is unreachable",
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        )

        # -- cache
        backend = cache_manager.backend_name
        statuses.append(
            {
                "name": "Redis",
                "status": "up" if backend == "redis" else "degraded",
                "detail": (
                    None
                    if backend == "redis"
                    else "Using the in-process cache fallback; Redis is not reachable."
                ),
            }
        )

        # -- docker
        engine = await self.docker.info()
        statuses.append(
            {
                "name": "Docker",
                "status": "up" if engine.available else "down",
                "detail": engine.error,
                "version": engine.version,
            }
        )

        # -- object storage
        storage_status = await StorageService(self.session).status()
        statuses.append(
            {
                "name": "Object storage",
                "status": "up" if storage_status.available else "degraded",
                "detail": storage_status.error or (f"{storage_status.backend} backend"),
            }
        )

        # -- plugins
        statuses.append(
            {
                "name": "Plugins",
                "status": "up" if self.settings.plugins_enabled else "disabled",
                "detail": None if self.settings.plugins_enabled else "Plugin system is disabled",
            }
        )

        # -- AI: always reported as unimplemented in v1 (ADR-0018)
        statuses.append(
            {
                "name": "AI",
                "status": "disabled",
                "detail": "Not implemented in v1 — provider interfaces only",
            }
        )
        return statuses

    async def health(self) -> dict[str, Any]:
        """Readiness payload for ``/health/ready``.

        The database is the only *hard* dependency: everything else degrades
        gracefully, so a Redis outage yields "degraded", not "unhealthy".
        """
        components = await self.service_statuses()
        database = next((c for c in components if c["name"] == "PostgreSQL"), None)

        if database is not None and database["status"] != "up":
            overall = "unhealthy"
        elif any(c["status"] == "down" for c in components if c["name"] != "Docker"):
            overall = "degraded"
        elif any(c["status"] == "degraded" for c in components):
            overall = "degraded"
        else:
            overall = "healthy"

        return {
            "status": overall,
            "version": self.settings.version,
            "environment": self.settings.env.value,
            "uptime_seconds": round(time.time() - _PROCESS_STARTED_AT, 2),
            "timestamp": utcnow(),
            "components": [
                {
                    "name": c["name"],
                    "status": c["status"],
                    "detail": c.get("detail"),
                    "latency_ms": c.get("latency_ms"),
                }
                for c in components
            ],
        }

    def system_info(self) -> dict[str, Any]:
        """Static platform information plus the feature flags the UI reads.

        The frontend uses ``features`` to hide whole navigation sections rather
        than render controls that would fail — notably ``ai``, which is false
        in every v1 build.
        """
        return {
            "project_name": self.settings.project_name,
            "version": self.settings.version,
            "environment": self.settings.env.value,
            "api_version": "v1",
            "started_at": datetime.fromtimestamp(_PROCESS_STARTED_AT, tz=UTC),
            "uptime_seconds": round(time.time() - _PROCESS_STARTED_AT, 2),
            "python_version": sys.version.split()[0],
            "platform": f"{platform.system()} {platform.release()}",
            "hostname": platform.node(),
            "features": {
                "docker": self.settings.docker_enabled,
                "docker_exec": self.settings.docker_exec_enabled,
                "plugins": self.settings.plugins_enabled,
                "marketplace": self.settings.plugins_enabled,
                "metrics": self.settings.metrics_enabled,
                "rate_limiting": self.settings.rate_limit_enabled,
                "csrf": self.settings.csrf_enabled,
                "resource_history": self.settings.resource_history_enabled,
                "snapshot_volume_capture": self.settings.snapshot_volume_capture_enabled,
                "image_build": self.settings.image_build_enabled,
                # Both gates, because a terminal needs exec too: an operator who
                # disabled exec did not mean "except the good version".
                "terminal": self.settings.terminal_enabled and self.settings.docker_exec_enabled,
                "terminal_recording": self.settings.terminal_recording_enabled,
                "exposure": self.settings.exposure_enabled,
                "workbench": self.settings.workbench_enabled,
                "challenges": True,
                "object_storage": True,
                "reports": True,
                "ai": False,  # never true in v1 — ADR-0018
            },
        }

    def update_info(self) -> dict[str, Any]:
        """Update availability.

        v1 performs no remote version check — this is a local-first platform and
        silently contacting an update server would violate that. The response
        makes the absence explicit via ``check_performed=false``.
        """
        return {
            "current_version": self.settings.version,
            "latest_version": None,
            "update_available": False,
            "check_performed": False,
            "checked_at": None,
            "notes": (
                "CyberForge does not contact any remote server to check for updates. "
                "Update by pulling a new release and running `docker compose up -d --build`."
            ),
        }
