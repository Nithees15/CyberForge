# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Host resource monitoring.

Design constraint: "memory usage while idle should stay as low as possible"
(ADR-0009). Consequently this service performs **no background polling**.
Samples are computed on demand and memoised for
``CYBERFORGE_METRICS_CACHE_TTL_SECONDS`` (3s by default), so a dashboard with
several widgets and a Prometheus scrape all share one measurement.

CPU percent is computed as a delta against the previous sample rather than by
calling ``psutil.cpu_percent(interval=1)``, which would block a worker thread
for a full second on every request.
"""

from __future__ import annotations

import asyncio
import os
import platform
import socket
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.services.docker.adapter import DockerAdapter

logger = get_logger(__name__)

#: Fraction of *currently available* memory kept in reserve for the host and the
#: platform itself when deciding whether another lab can be started.
#
# Deliberately a fraction of available rather than total memory. Reserving 15%
# of *total* means a host with 16 GB installed and 2 GB free reports zero
# headroom — the reserve (2.4 GB) exceeds what is actually free — and the
# platform refuses to start anything despite gigabytes being available. Scaling
# the reserve to what is free keeps the guard proportionate.
HOST_MEMORY_RESERVE_RATIO = 0.15

#: Absolute floor. A lab start is refused when this much memory would not remain
#: free afterwards, regardless of the ratio above.
MIN_FREE_MEMORY_MB = 512


@dataclass(slots=True)
class _CpuDelta:
    """Previous CPU time reading, used to compute a non-blocking percentage."""

    times: Any = None
    per_core: list[Any] = field(default_factory=list)
    monotonic: float = 0.0


class ResourceMonitor:
    """Samples host CPU, memory, disk, I/O and the process footprint."""

    def __init__(
        self,
        settings: Settings | None = None,
        docker: DockerAdapter | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._docker = docker
        self._cache: dict[str, Any] | None = None
        self._cache_expires_at: float = 0.0
        self._lock = asyncio.Lock()
        self._cpu_delta = _CpuDelta()
        self._started_at = time.time()
        self._psutil: Any = None

    # ------------------------------------------------------------- internals
    def _ensure_psutil(self) -> Any:
        """Import psutil on first use rather than at module import."""
        if self._psutil is None:
            import psutil  # noqa: PLC0415 — lazy by design

            self._psutil = psutil
            # Prime the CPU counters so the first real sample has a baseline.
            self._psutil.cpu_percent(interval=None)
        return self._psutil

    def set_docker(self, docker: DockerAdapter) -> None:
        self._docker = docker

    @property
    def uptime_seconds(self) -> float:
        return time.time() - self._started_at

    # ------------------------------------------------------------ collection
    def _collect_cpu(self) -> dict[str, Any]:
        psutil = self._ensure_psutil()
        now = time.monotonic()
        warming_up = self._cpu_delta.times is None

        # cpu_percent(interval=None) returns utilisation since the previous
        # call — non-blocking, which is exactly what an on-demand sampler needs.
        percent = float(psutil.cpu_percent(interval=None))
        per_core = [float(value) for value in psutil.cpu_percent(interval=None, percpu=True)]

        self._cpu_delta.times = psutil.cpu_times()
        self._cpu_delta.monotonic = now

        load_average: list[float] | None = None
        if hasattr(os, "getloadavg"):
            try:
                load_average = [round(value, 2) for value in os.getloadavg()]
            except (OSError, AttributeError):
                load_average = None

        frequency_mhz: float | None = None
        try:
            freq = psutil.cpu_freq()
            frequency_mhz = round(freq.current, 1) if freq else None
        except Exception:  # noqa: BLE001 — unavailable in many containers
            frequency_mhz = None

        return {
            "percent": round(percent, 2),
            "count_physical": psutil.cpu_count(logical=False) or 0,
            "count_logical": psutil.cpu_count(logical=True) or 0,
            "per_core_percent": [round(v, 2) for v in per_core],
            "load_average": load_average,
            "frequency_mhz": frequency_mhz,
            "warming_up": warming_up,
        }

    def _collect_memory(self) -> dict[str, Any]:
        psutil = self._ensure_psutil()
        virtual = psutil.virtual_memory()
        try:
            swap = psutil.swap_memory()
            swap_total, swap_used, swap_percent = swap.total, swap.used, swap.percent
        except Exception:  # noqa: BLE001 — no swap in many containers
            swap_total = swap_used = 0
            swap_percent = 0.0

        return {
            "total_bytes": virtual.total,
            "available_bytes": virtual.available,
            "used_bytes": virtual.used,
            "free_bytes": getattr(virtual, "free", virtual.available),
            "percent": round(virtual.percent, 2),
            "swap_total_bytes": swap_total,
            "swap_used_bytes": swap_used,
            "swap_percent": round(swap_percent, 2),
        }

    def _collect_disks(self) -> list[dict[str, Any]]:
        psutil = self._ensure_psutil()
        results: list[dict[str, Any]] = []
        seen: set[str] = set()

        candidates = list(self._settings.metrics_disk_paths)
        if not candidates:
            candidates = ["/"]
        # On Windows the configured POSIX default does not exist; fall back to
        # the drive the application is installed on.
        if platform.system() == "Windows":
            candidates = [os.path.splitdrive(os.path.abspath(os.sep))[0] + os.sep]

        partitions = {}
        try:
            for part in psutil.disk_partitions(all=False):
                partitions[part.mountpoint] = part
        except Exception:  # noqa: BLE001
            partitions = {}

        for path in candidates:
            if path in seen:
                continue
            seen.add(path)
            try:
                usage = psutil.disk_usage(path)
            except (OSError, PermissionError) as exc:
                logger.debug("disk_usage_unavailable", path=path, error=str(exc))
                continue
            partition = partitions.get(path)
            results.append(
                {
                    "path": path,
                    "device": getattr(partition, "device", None),
                    "filesystem": getattr(partition, "fstype", None),
                    "total_bytes": usage.total,
                    "used_bytes": usage.used,
                    "free_bytes": usage.free,
                    "percent": round(usage.percent, 2),
                }
            )
        return results

    def _collect_disk_io(self) -> dict[str, Any] | None:
        psutil = self._ensure_psutil()
        try:
            io = psutil.disk_io_counters()
        except Exception:  # noqa: BLE001
            return None
        if io is None:
            return None
        return {
            "read_bytes": io.read_bytes,
            "write_bytes": io.write_bytes,
            "read_count": io.read_count,
            "write_count": io.write_count,
        }

    def _collect_network_io(self) -> dict[str, Any] | None:
        psutil = self._ensure_psutil()
        try:
            io = psutil.net_io_counters()
        except Exception:  # noqa: BLE001
            return None
        if io is None:
            return None
        return {
            "bytes_sent": io.bytes_sent,
            "bytes_received": io.bytes_recv,
            "packets_sent": io.packets_sent,
            "packets_received": io.packets_recv,
            "errors_in": io.errin,
            "errors_out": io.errout,
        }

    def _collect_process(self) -> dict[str, Any]:
        psutil = self._ensure_psutil()
        process = psutil.Process()
        with process.oneshot():
            memory = process.memory_info()
            try:
                open_files = len(process.open_files())
            except Exception:  # noqa: BLE001 — needs elevated rights on some hosts
                open_files = None
            return {
                "pid": process.pid,
                "rss_bytes": memory.rss,
                "vms_bytes": memory.vms,
                "cpu_percent": round(process.cpu_percent(interval=None), 2),
                "threads": process.num_threads(),
                "open_files": open_files,
                "uptime_seconds": round(self.uptime_seconds, 2),
            }

    def _collect_host(self) -> dict[str, Any]:
        psutil = self._ensure_psutil()
        try:
            boot_time = datetime.fromtimestamp(psutil.boot_time(), tz=UTC)
        except Exception:  # noqa: BLE001
            boot_time = None
        return {
            "hostname": socket.gethostname(),
            "platform": f"{platform.system()} {platform.release()}",
            "boot_time": boot_time,
        }

    async def _collect_docker(self) -> dict[str, Any]:
        if self._docker is None:
            return {"available": False, "error": "Docker integration is not initialised."}
        info = await self._docker.info()
        if not info.available:
            return {"available": False, "error": info.error}

        # Container counts come from `info()`; volumes and networks require
        # separate listings, which are only worth the round-trip when the
        # engine is actually reachable.
        try:
            volumes = len(await self._docker.list_volumes())
            networks = len(await self._docker.list_networks())
        except Exception:  # noqa: BLE001 — a monitoring call must not fail a request
            volumes = networks = 0

        return {
            "available": True,
            "containers_running": info.containers_running,
            "containers_paused": info.containers_paused,
            "containers_stopped": info.containers_stopped,
            "containers_total": info.containers_total,
            "images": info.images_total,
            "volumes": volumes,
            "networks": networks,
            "error": None,
        }

    # ---------------------------------------------------------------- public
    async def sample(self, *, force: bool = False) -> dict[str, Any]:
        """Return a resource snapshot, honouring the short-lived cache.

        The blocking psutil work runs in a thread so the event loop is never
        stalled by a slow ``/proc`` read or a hung network filesystem.
        """
        now = time.monotonic()
        if not force and self._cache is not None and now < self._cache_expires_at:
            return {**self._cache, "cached": True}

        async with self._lock:
            # Re-check: another coroutine may have refreshed while we waited.
            now = time.monotonic()
            if not force and self._cache is not None and now < self._cache_expires_at:
                return {**self._cache, "cached": True}

            def _blocking_sample() -> dict[str, Any]:
                return {
                    "cpu": self._collect_cpu(),
                    "memory": self._collect_memory(),
                    "disks": self._collect_disks(),
                    "disk_io": self._collect_disk_io(),
                    "network_io": self._collect_network_io(),
                    "process": self._collect_process(),
                    **self._collect_host(),
                }

            try:
                data = await asyncio.to_thread(_blocking_sample)
            except Exception as exc:  # noqa: BLE001 — degrade rather than 500
                logger.warning("resource_sample_failed", error=str(exc))
                data = _empty_sample()

            data["docker"] = await self._collect_docker()
            data["captured_at"] = datetime.now(UTC)
            data["cached"] = False

            self._cache = data
            self._cache_expires_at = time.monotonic() + self._settings.metrics_cache_ttl_seconds
            return data

    async def availability(
        self, *, allocated_memory_mb: int = 0, allocated_cpu_cores: float = 0.0
    ) -> dict[str, Any]:
        """Decide whether there is headroom to start another lab.

        Uses *actual* free memory rather than the sum of declared lab limits,
        because containers rarely use their full budget and refusing a start on
        paper-limits alone would be needlessly restrictive.
        """
        snapshot = await self.sample()
        memory = snapshot.get("memory", {})
        disks = snapshot.get("disks", []) or [{}]
        cpu = snapshot.get("cpu", {})

        available_bytes = int(memory.get("available_bytes", 0))
        reserve_bytes = int(available_bytes * HOST_MEMORY_RESERVE_RATIO)
        usable_bytes = max(available_bytes - reserve_bytes, 0)
        memory_available_mb = usable_bytes // (1024 * 1024)

        primary_disk = disks[0] if disks else {}
        disk_available_mb = int(primary_disk.get("free_bytes", 0)) // (1024 * 1024)

        logical_cores = float(cpu.get("count_logical", 0) or 0)
        cpu_in_use = logical_cores * float(cpu.get("percent", 0.0)) / 100.0
        cpu_available = max(logical_cores - cpu_in_use, 0.0)

        can_start = True
        reason: str | None = None
        if memory_available_mb < MIN_FREE_MEMORY_MB:
            can_start = False
            reason = (
                f"Only {memory_available_mb} MB of memory is available "
                f"(a {MIN_FREE_MEMORY_MB} MB floor is enforced to keep the host responsive)."
            )
        elif disk_available_mb < 1024:
            can_start = False
            reason = f"Only {disk_available_mb} MB of disk space is free."

        return {
            "cpu_cores_available": round(cpu_available, 2),
            "memory_available_mb": memory_available_mb,
            "disk_available_mb": disk_available_mb,
            "can_start_lab": can_start,
            "reason": reason,
            "allocated_memory_mb": allocated_memory_mb,
            "allocated_cpu_cores": round(allocated_cpu_cores, 2),
        }

    def invalidate(self) -> None:
        """Drop the cached sample — used after an operation changes the picture."""
        self._cache = None
        self._cache_expires_at = 0.0


def _empty_sample() -> dict[str, Any]:
    """Structurally valid zeroed sample, returned when collection fails.

    Returning a well-formed but empty snapshot keeps the dashboard rendering
    instead of collapsing the whole page over an unreadable ``/proc`` entry.
    """
    return {
        "cpu": {
            "percent": 0.0,
            "count_physical": 0,
            "count_logical": 0,
            "per_core_percent": [],
            "load_average": None,
            "frequency_mhz": None,
            "warming_up": True,
        },
        "memory": {
            "total_bytes": 0,
            "available_bytes": 0,
            "used_bytes": 0,
            "free_bytes": 0,
            "percent": 0.0,
            "swap_total_bytes": 0,
            "swap_used_bytes": 0,
            "swap_percent": 0.0,
        },
        "disks": [],
        "disk_io": None,
        "network_io": None,
        "process": {
            "pid": os.getpid(),
            "rss_bytes": 0,
            "vms_bytes": 0,
            "cpu_percent": 0.0,
            "threads": 0,
            "open_files": None,
            "uptime_seconds": 0.0,
        },
        "hostname": socket.gethostname(),
        "platform": f"{platform.system()} {platform.release()}",
        "boot_time": None,
    }


_monitor: ResourceMonitor | None = None


def get_resource_monitor() -> ResourceMonitor:
    """Return the process-wide monitor singleton."""
    global _monitor  # noqa: PLW0603 — application-scoped singleton
    if _monitor is None:
        _monitor = ResourceMonitor()
    return _monitor


def set_resource_monitor(monitor: ResourceMonitor | None) -> None:
    """Override the monitor — used by tests."""
    global _monitor  # noqa: PLW0603
    _monitor = monitor
