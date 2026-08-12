# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Docker integration.

Selects the adapter implementation once at application startup and hands the
same instance to every request. Callers depend on the ``DockerAdapter``
protocol, never on a concrete class (ADR-0008).
"""

from __future__ import annotations

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.metrics import set_docker_available
from app.services.docker.adapter import (
    ContainerInfo,
    ContainerSpec,
    ContainerStatsInfo,
    DockerAdapter,
    EngineInfo,
    ExecResult,
    ImageInfo,
    MountSpec,
    NetworkInfo,
    NetworkSpec,
    PortBinding,
    VolumeInfo,
)
from app.services.docker.engine import DockerEngineAdapter
from app.services.docker.null import NullDockerAdapter

logger = get_logger(__name__)

__all__ = [
    "ContainerInfo",
    "ContainerSpec",
    "ContainerStatsInfo",
    "DockerAdapter",
    "DockerEngineAdapter",
    "EngineInfo",
    "ExecResult",
    "ImageInfo",
    "MountSpec",
    "NetworkInfo",
    "NetworkSpec",
    "NullDockerAdapter",
    "PortBinding",
    "VolumeInfo",
    "get_docker",
    "initialize_docker",
    "set_docker_adapter",
    "shutdown_docker",
]

_adapter: DockerAdapter | None = None


async def initialize_docker(settings: Settings | None = None) -> DockerAdapter:
    """Choose and connect an adapter. Called once during startup.

    A failure to reach the engine is *not* a startup failure — the platform
    boots with a :class:`NullDockerAdapter` and reports the reason through the
    API and the dashboard.
    """
    global _adapter  # noqa: PLW0603 — application-scoped singleton
    settings = settings or get_settings()

    if not settings.docker_enabled:
        logger.info("docker_disabled_by_configuration")
        _adapter = NullDockerAdapter(
            "Docker integration is disabled (CYBERFORGE_DOCKER_ENABLED=false)."
        )
        set_docker_available(False)
        return _adapter

    engine = DockerEngineAdapter(settings)
    if await engine.ping():
        _adapter = engine
        set_docker_available(True)
        return _adapter

    await engine.close()
    _adapter = NullDockerAdapter(
        "Could not reach the Docker engine at "
        f"'{settings.docker_host}'. Check that Docker is running and that the socket is mounted "
        "into this container."
    )
    set_docker_available(False)
    return _adapter


def get_docker() -> DockerAdapter:
    """Return the active adapter, defaulting to the null implementation."""
    if _adapter is None:
        return NullDockerAdapter("Docker integration has not been initialised.")
    return _adapter


def set_docker_adapter(adapter: DockerAdapter | None) -> None:
    """Override the adapter — used by the test suite to inject a fake."""
    global _adapter  # noqa: PLW0603
    _adapter = adapter


async def shutdown_docker() -> None:
    global _adapter  # noqa: PLW0603
    if _adapter is not None:
        await _adapter.close()
        _adapter = None
