# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Prometheus instrumentation.

Exposes application, domain and host metrics on ``/metrics`` in the standard
text exposition format. Scraped by the ``prometheus`` compose service and
visualised by the bundled Grafana dashboards.

Host gauges (CPU/RAM/disk) are refreshed *lazily at scrape time* via a collector
callback rather than by a background task, keeping the idle process free of
timers (ADR-0009).
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any, Final

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

#: A dedicated registry keeps CyberForge metrics separate from library defaults
#: and makes the test suite deterministic.
REGISTRY: Final = CollectorRegistry(auto_describe=True)

NAMESPACE: Final = "cyberforge"

# ------------------------------------------------------------------ HTTP layer
http_requests_total = Counter(
    "http_requests_total",
    "Total HTTP requests processed.",
    labelnames=("method", "path", "status"),
    namespace=NAMESPACE,
    registry=REGISTRY,
)

http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency.",
    labelnames=("method", "path"),
    namespace=NAMESPACE,
    registry=REGISTRY,
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

http_requests_in_flight = Gauge(
    "http_requests_in_flight",
    "HTTP requests currently being processed.",
    namespace=NAMESPACE,
    registry=REGISTRY,
)

# ---------------------------------------------------------------- domain layer
labs_total = Gauge(
    "labs_total",
    "Labs known to the platform, by status.",
    labelnames=("status",),
    namespace=NAMESPACE,
    registry=REGISTRY,
)

lab_operations_total = Counter(
    "lab_operations_total",
    "Lab lifecycle operations attempted.",
    labelnames=("operation", "result"),
    namespace=NAMESPACE,
    registry=REGISTRY,
)

containers_total = Gauge(
    "containers_total",
    "Docker containers visible to CyberForge, by state.",
    labelnames=("state",),
    namespace=NAMESPACE,
    registry=REGISTRY,
)

docker_available = Gauge(
    "docker_available",
    "1 when the Docker engine is reachable, 0 otherwise.",
    namespace=NAMESPACE,
    registry=REGISTRY,
)

auth_events_total = Counter(
    "auth_events_total",
    "Authentication events.",
    labelnames=("event", "result"),
    namespace=NAMESPACE,
    registry=REGISTRY,
)

plugin_loads_total = Counter(
    "plugin_loads_total",
    "Plugin load attempts.",
    labelnames=("result",),
    namespace=NAMESPACE,
    registry=REGISTRY,
)

plugins_loaded = Gauge(
    "plugins_loaded",
    "Plugins currently loaded.",
    namespace=NAMESPACE,
    registry=REGISTRY,
)

db_queries_total = Counter(
    "db_queries_total",
    "Database operations issued through the repository layer.",
    labelnames=("repository", "operation"),
    namespace=NAMESPACE,
    registry=REGISTRY,
)

# ------------------------------------------------------------------ host layer
system_cpu_percent = Gauge(
    "system_cpu_percent",
    "Host CPU utilisation percentage.",
    namespace=NAMESPACE,
    registry=REGISTRY,
)

system_memory_bytes = Gauge(
    "system_memory_bytes",
    "Host memory in bytes.",
    labelnames=("kind",),  # total | used | available
    namespace=NAMESPACE,
    registry=REGISTRY,
)

system_disk_bytes = Gauge(
    "system_disk_bytes",
    "Host disk capacity in bytes.",
    labelnames=("path", "kind"),  # total | used | free
    namespace=NAMESPACE,
    registry=REGISTRY,
)

process_memory_bytes = Gauge(
    "process_memory_bytes",
    "Resident set size of the CyberForge backend process.",
    namespace=NAMESPACE,
    registry=REGISTRY,
)

app_info = Gauge(
    "app_info",
    "Static application information (always 1).",
    labelnames=("version", "environment"),
    namespace=NAMESPACE,
    registry=REGISTRY,
)

build_timestamp_seconds = Gauge(
    "build_timestamp_seconds",
    "Unix timestamp of process start.",
    namespace=NAMESPACE,
    registry=REGISTRY,
)


#: Callback registered by the resource monitor to refresh host gauges on scrape.
_scrape_hook: Callable[[], Awaitable[None]] | None = None


def register_scrape_hook(hook: Callable[[], Awaitable[None]]) -> None:
    """Register an async callback invoked immediately before each scrape."""
    global _scrape_hook  # noqa: PLW0603 — module-level singleton by design
    _scrape_hook = hook


def initialize_metrics() -> None:
    """Set static gauges. Called once during application startup."""
    settings = get_settings()
    app_info.labels(version=settings.version, environment=settings.env.value).set(1)
    build_timestamp_seconds.set(time.time())
    docker_available.set(0)


def normalize_path(request: Request) -> str:
    """Collapse a URL to its route template so ids don't explode cardinality.

    ``/api/v1/labs/3f2a.../start`` becomes ``/api/v1/labs/{lab_id}/start``.
    """
    route = request.scope.get("route")
    path_format = getattr(route, "path_format", None) or getattr(route, "path", None)
    if isinstance(path_format, str):
        return path_format
    return "unmatched"


def observe_request(method: str, path: str, status: int, duration_seconds: float) -> None:
    http_requests_total.labels(method=method, path=path, status=str(status)).inc()
    http_request_duration_seconds.labels(method=method, path=path).observe(duration_seconds)


def record_lab_operation(operation: str, *, success: bool) -> None:
    lab_operations_total.labels(
        operation=operation, result="success" if success else "failure"
    ).inc()


def record_auth_event(event: str, *, success: bool) -> None:
    auth_events_total.labels(event=event, result="success" if success else "failure").inc()


def record_db_query(repository: str, operation: str) -> None:
    db_queries_total.labels(repository=repository, operation=operation).inc()


def set_lab_counts(counts: dict[str, int]) -> None:
    labs_total.clear()
    for status, count in counts.items():
        labs_total.labels(status=status).set(count)


def set_container_counts(counts: dict[str, int]) -> None:
    containers_total.clear()
    for state, count in counts.items():
        containers_total.labels(state=state).set(count)


def set_docker_available(available: bool) -> None:
    docker_available.set(1 if available else 0)


def apply_system_sample(sample: dict[str, Any]) -> None:
    """Project a resource-monitor sample onto the Prometheus gauges."""
    cpu = sample.get("cpu") or {}
    if (percent := cpu.get("percent")) is not None:
        system_cpu_percent.set(float(percent))

    memory = sample.get("memory") or {}
    for kind in ("total", "used", "available"):
        if (value := memory.get(f"{kind}_bytes")) is not None:
            system_memory_bytes.labels(kind=kind).set(float(value))

    for disk in sample.get("disks", []) or []:
        path = str(disk.get("path", "/"))
        for kind in ("total", "used", "free"):
            if (value := disk.get(f"{kind}_bytes")) is not None:
                system_disk_bytes.labels(path=path, kind=kind).set(float(value))

    process = sample.get("process") or {}
    if (rss := process.get("rss_bytes")) is not None:
        process_memory_bytes.set(float(rss))


async def render_metrics() -> Response:
    """Render the exposition payload, refreshing host gauges first."""
    if _scrape_hook is not None:
        try:
            await _scrape_hook()
        except Exception as exc:  # noqa: BLE001 — a scrape must never 500
            logger.warning("metrics_scrape_hook_failed", error=str(exc))
    payload = generate_latest(REGISTRY)
    return Response(content=payload, media_type=CONTENT_TYPE_LATEST)
