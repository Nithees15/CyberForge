# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""No-op Docker adapter used when the engine is unreachable or disabled.

Reads return empty results so every list endpoint renders an honest empty state.
Writes raise :class:`DockerUnavailableError`, which the API layer maps to a 503
with an actionable message rather than an opaque 500 (ADR-0008).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from app.core.errors import DockerUnavailableError
from app.services.docker.adapter import (
    BuildEvent,
    BuildSpec,
    ContainerInfo,
    ContainerSpec,
    ContainerStatsInfo,
    EngineInfo,
    ExecResult,
    ImageInfo,
    NetworkInfo,
    NetworkSpec,
    VolumeInfo,
)


class NullDockerAdapter:
    """Implements :class:`~app.services.docker.adapter.DockerAdapter` with no engine."""

    def __init__(self, reason: str | None = None) -> None:
        self._reason = reason or "The Docker engine is not available."

    # ------------------------------------------------------------- lifecycle
    @property
    def available(self) -> bool:
        return False

    @property
    def reason(self) -> str:
        return self._reason

    async def ping(self) -> bool:
        return False

    async def info(self) -> EngineInfo:
        return EngineInfo(available=False, error=self._reason)

    async def close(self) -> None:
        return None

    def _unavailable(self) -> DockerUnavailableError:
        return DockerUnavailableError(self._reason)

    # ------------------------------------------------------------ containers
    async def list_containers(
        self, *, all_containers: bool = True, labels: dict[str, str] | None = None
    ) -> list[ContainerInfo]:
        return []

    async def get_container(self, container_id: str) -> ContainerInfo | None:
        return None

    async def create_container(self, spec: ContainerSpec) -> ContainerInfo:
        raise self._unavailable()

    async def start_container(self, container_id: str) -> None:
        raise self._unavailable()

    async def stop_container(self, container_id: str, *, timeout: int = 10) -> None:
        raise self._unavailable()

    async def restart_container(self, container_id: str, *, timeout: int = 10) -> None:
        raise self._unavailable()

    async def pause_container(self, container_id: str) -> None:
        raise self._unavailable()

    async def unpause_container(self, container_id: str) -> None:
        raise self._unavailable()

    async def remove_container(
        self, container_id: str, *, force: bool = False, volumes: bool = False
    ) -> None:
        raise self._unavailable()

    async def container_logs(
        self,
        container_id: str,
        *,
        tail: int = 200,
        since: datetime | None = None,
        timestamps: bool = False,
    ) -> list[str]:
        return []

    async def container_stats(self, container_id: str) -> ContainerStatsInfo | None:
        return None

    async def exec_command(
        self,
        container_id: str,
        command: list[str],
        *,
        workdir: str | None = None,
        user: str | None = None,
        environment: dict[str, str] | None = None,
        timeout: int = 30,
    ) -> ExecResult:
        raise self._unavailable()

    async def exec_start_interactive(
        self,
        container_id: str,
        command: list[str],
        *,
        rows: int = 24,
        cols: int = 80,
        user: str | None = None,
        workdir: str | None = None,
    ) -> Any:
        raise self._unavailable()

    # -------------------------------------------------------------- archives
    async def get_archive(self, container_id: str, path: str, *, max_bytes: int) -> bytes:
        # Not an empty archive: an empty tar is indistinguishable from a volume
        # that genuinely holds nothing, and a snapshot would then record a
        # successful capture of data it never read.
        raise self._unavailable()

    async def put_archive(self, container_id: str, path: str, data: bytes) -> None:
        raise self._unavailable()

    # -------------------------------------------------------------- networks
    async def list_networks(self, *, labels: dict[str, str] | None = None) -> list[NetworkInfo]:
        return []

    async def get_network(self, network_id: str) -> NetworkInfo | None:
        return None

    async def create_network(self, spec: NetworkSpec) -> NetworkInfo:
        raise self._unavailable()

    async def remove_network(self, network_id: str) -> None:
        raise self._unavailable()

    async def connect_container(
        self, network_id: str, container_id: str, *, aliases: list[str] | None = None
    ) -> None:
        raise self._unavailable()

    async def disconnect_container(
        self, network_id: str, container_id: str, *, force: bool = False
    ) -> None:
        raise self._unavailable()

    # ------------------------------------------------------ images & volumes
    async def list_images(self) -> list[ImageInfo]:
        return []

    async def build_image(self, spec: BuildSpec) -> AsyncIterator[BuildEvent]:
        """Refuse loudly.

        An async generator, so the signature matches the Protocol — the body
        raises on first iteration rather than at call time, which is the same
        shape the engine has.
        """
        raise self._unavailable()
        yield BuildEvent()  # pragma: no cover — unreachable, makes this a generator

    async def pull_image(self, reference: str) -> ImageInfo:
        raise self._unavailable()

    async def remove_image(self, image_id: str, *, force: bool = False) -> None:
        raise self._unavailable()

    async def image_exists(self, reference: str) -> bool:
        return False

    async def list_volumes(self, *, labels: dict[str, str] | None = None) -> list[VolumeInfo]:
        return []

    async def create_volume(self, name: str, *, labels: dict[str, str] | None = None) -> VolumeInfo:
        raise self._unavailable()

    async def remove_volume(self, name: str, *, force: bool = False) -> None:
        raise self._unavailable()

    # ----------------------------------------------------------- maintenance
    async def prune(self, resource: str) -> tuple[list[str], int]:
        raise self._unavailable()
