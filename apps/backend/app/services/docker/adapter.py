# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Docker adapter contract and transport-neutral data types (ADR-0008).

Nothing above this module imports ``docker`` directly. The protocol is satisfied
by :class:`~app.services.docker.engine.DockerEngineAdapter` when an engine is
reachable and by :class:`~app.services.docker.null.NullDockerAdapter` when it is
not, so every caller has one code path and the "Docker is unavailable" state is
a normal, typed outcome rather than an exception in the middle of a request.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable


@dataclass(slots=True)
class PortBinding:
    container_port: int
    protocol: str = "tcp"
    host_port: int | None = None
    host_ip: str | None = None


@dataclass(slots=True)
class MountSpec:
    source: str
    target: str
    type: str = "volume"  # volume | bind | tmpfs
    read_only: bool = False


@dataclass(slots=True)
class ContainerSpec:
    """Everything needed to create one container.

    A plain dataclass rather than a Docker SDK structure, so the lab service can
    build it, snapshot it and diff it without importing docker-py.
    """

    name: str
    image: str
    command: str | list[str] | None = None
    entrypoint: str | list[str] | None = None
    environment: dict[str, str] = field(default_factory=dict)
    ports: list[PortBinding] = field(default_factory=list)
    mounts: list[MountSpec] = field(default_factory=list)
    networks: list[str] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)
    working_dir: str | None = None
    user: str | None = None
    cpu_limit: float | None = None
    memory_limit_mb: int | None = None
    restart_policy: str = "unless-stopped"
    cap_add: list[str] = field(default_factory=list)
    cap_drop: list[str] = field(default_factory=lambda: ["ALL"])
    privileged: bool = False
    healthcheck: dict[str, Any] | None = None
    hostname: str | None = None


@dataclass(slots=True)
class NetworkSpec:
    name: str
    driver: str = "bridge"
    subnet: str | None = None
    gateway: str | None = None
    ip_range: str | None = None
    internal: bool = True
    attachable: bool = True
    enable_ipv6: bool = False
    labels: dict[str, str] = field(default_factory=dict)
    options: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class ContainerInfo:
    """Normalised view of a container as reported by the engine."""

    id: str
    name: str
    image: str
    state: str
    status: str
    image_id: str | None = None
    health: str | None = None
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    exit_code: int | None = None
    restart_count: int = 0
    labels: dict[str, str] = field(default_factory=dict)
    networks: list[str] = field(default_factory=list)
    ports: list[PortBinding] = field(default_factory=list)
    mounts: list[MountSpec] = field(default_factory=list)
    command: str | None = None
    entrypoint: str | None = None
    working_dir: str | None = None
    user: str | None = None
    environment: dict[str, str] = field(default_factory=dict)
    restart_policy: str | None = None
    platform: str | None = None
    resource_limits: dict[str, Any] = field(default_factory=dict)
    network_settings: dict[str, Any] = field(default_factory=dict)

    @property
    def short_id(self) -> str:
        return self.id[:12]


@dataclass(slots=True)
class NetworkInfo:
    id: str
    name: str
    driver: str
    scope: str = "local"
    internal: bool = False
    attachable: bool = False
    enable_ipv6: bool = False
    subnet: str | None = None
    gateway: str | None = None
    labels: dict[str, str] = field(default_factory=dict)
    containers: list[dict[str, Any]] = field(default_factory=list)
    created_at: datetime | None = None


@dataclass(slots=True)
class ImageInfo:
    id: str
    tags: list[str] = field(default_factory=list)
    size_bytes: int = 0
    created_at: datetime | None = None
    architecture: str | None = None
    os: str | None = None
    labels: dict[str, str] = field(default_factory=dict)

    @property
    def short_id(self) -> str:
        return self.id.replace("sha256:", "")[:12]


@dataclass(slots=True)
class BuildSpec:
    """What to build. There is no directory context.

    A `build:` context is a path on the *author's* machine, which is not on the
    server. Files therefore arrive inline and a tar is synthesised from them, so
    what gets built is exactly what was submitted and reviewable as such.
    """

    reference: str
    dockerfile: str
    #: ``[{"path": "app/server.py", "content": "..."}]``, placed beside the
    #: Dockerfile. Paths are relative and normalised before they get here.
    files: list[dict[str, str]] = field(default_factory=list)
    build_args: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    timeout_seconds: int = 1800


@runtime_checkable
class ExecSession(Protocol):
    """A live pty attached to a container.

    Deliberately minimal. Everything docker-py's raw socket makes awkward —
    demultiplexing, partial frames, blocking reads, close semantics — stays
    inside ``engine.py``; callers see four methods (ADR-0057).
    """

    async def read(self, timeout: float | None = None) -> bytes:
        """Next chunk of output. Empty bytes means the pty closed."""
        ...

    async def write(self, data: bytes) -> None: ...

    async def resize(self, *, rows: int, cols: int) -> None:
        """Tell the pty its new size.

        Without this `top`, `vim` and `less` render into the wrong geometry and
        redraw incorrectly — the classic symptom of a terminal that "works" but
        is subtly broken.
        """
        ...

    async def close(self) -> None: ...


@dataclass(slots=True)
class BuildEvent:
    """One increment of build progress.

    ``stream`` carries log text; ``image_id`` is set exactly once, on the final
    event of a successful build; ``error`` is set on failure. Modelling all
    three as one event type means a caller drains a single iterator rather than
    juggling a callback per outcome.
    """

    stream: str = ""
    image_id: str | None = None
    error: str | None = None


@dataclass(slots=True)
class VolumeInfo:
    name: str
    driver: str = "local"
    mountpoint: str | None = None
    created_at: datetime | None = None
    labels: dict[str, str] = field(default_factory=dict)
    scope: str = "local"
    size_bytes: int | None = None


@dataclass(slots=True)
class ContainerStatsInfo:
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


@dataclass(slots=True)
class ExecResult:
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    truncated: bool = False


@dataclass(slots=True)
class EngineInfo:
    """Engine health and inventory. ``available=False`` is a valid state."""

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
    error: str | None = None


@runtime_checkable
class DockerAdapter(Protocol):
    """Async facade over the Docker engine.

    Implementations must never raise for *read* operations — an unreachable
    engine yields empty collections and ``EngineInfo(available=False)``. Write
    operations on an unavailable engine raise ``DockerUnavailableError``.
    """

    @property
    def available(self) -> bool: ...

    async def ping(self) -> bool: ...

    async def info(self) -> EngineInfo: ...

    async def close(self) -> None: ...

    # -- containers ---------------------------------------------------------
    async def list_containers(
        self, *, all_containers: bool = True, labels: dict[str, str] | None = None
    ) -> list[ContainerInfo]: ...

    async def get_container(self, container_id: str) -> ContainerInfo | None: ...

    async def create_container(self, spec: ContainerSpec) -> ContainerInfo: ...

    async def start_container(self, container_id: str) -> None: ...

    async def stop_container(self, container_id: str, *, timeout: int = 10) -> None: ...

    async def restart_container(self, container_id: str, *, timeout: int = 10) -> None: ...

    async def pause_container(self, container_id: str) -> None: ...

    async def unpause_container(self, container_id: str) -> None: ...

    async def remove_container(
        self, container_id: str, *, force: bool = False, volumes: bool = False
    ) -> None: ...

    async def container_logs(
        self,
        container_id: str,
        *,
        tail: int = 200,
        since: datetime | None = None,
        timestamps: bool = False,
    ) -> list[str]: ...

    async def container_stats(self, container_id: str) -> ContainerStatsInfo | None: ...

    async def exec_command(
        self,
        container_id: str,
        command: list[str],
        *,
        workdir: str | None = None,
        user: str | None = None,
        environment: dict[str, str] | None = None,
        timeout: int = 30,
    ) -> ExecResult: ...

    async def get_archive(self, container_id: str, path: str, *, max_bytes: int) -> bytes:
        """Read ``path`` out of a container as an uncompressed tar archive.

        ``max_bytes`` is a hard ceiling enforced *while streaming*, not after:
        the whole point is that a caller can ask for a volume without a large
        one being materialised in the API process first. Exceeding it raises
        rather than truncating — a silently short archive would restore as
        silent data loss.
        """
        ...

    async def put_archive(self, container_id: str, path: str, data: bytes) -> None:
        """Unpack a tar archive into ``path`` inside a container.

        ``path`` must already exist; Docker does not create it. Performed by the
        daemon from outside the container, so it is unaffected by the container's
        own capabilities or user.
        """
        ...

    # -- networks -----------------------------------------------------------
    async def list_networks(self, *, labels: dict[str, str] | None = None) -> list[NetworkInfo]: ...

    async def get_network(self, network_id: str) -> NetworkInfo | None: ...

    async def create_network(self, spec: NetworkSpec) -> NetworkInfo: ...

    async def remove_network(self, network_id: str) -> None: ...

    async def connect_container(
        self, network_id: str, container_id: str, *, aliases: list[str] | None = None
    ) -> None: ...

    async def disconnect_container(
        self, network_id: str, container_id: str, *, force: bool = False
    ) -> None: ...

    # -- images & volumes ---------------------------------------------------
    async def list_images(self) -> list[ImageInfo]: ...

    async def pull_image(self, reference: str) -> ImageInfo: ...

    async def exec_start_interactive(
        self,
        container_id: str,
        command: list[str],
        *,
        rows: int = 24,
        cols: int = 80,
        user: str | None = None,
        workdir: str | None = None,
    ) -> ExecSession:
        """Open a pty inside a container and return a handle to it.

        Distinct from :meth:`exec_command`, which runs one command to
        completion and captures its output. This is bidirectional and
        long-lived: it is what makes `vim`, `top` and tab completion work, and
        it is a different security surface — see ADR-0057 for why the
        authorisation for it happens over HTTP rather than here.
        """
        ...

    def build_image(self, spec: BuildSpec) -> AsyncIterator[BuildEvent]:
        """Build an image, yielding progress as it happens.

        An **async generator**, not a callback. docker-py's build API is a
        blocking iterator, and a callback would need the adapter to invoke
        caller code from inside a worker thread — pushing thread handling above
        the boundary ADR-0008 draws. Yielding keeps every thread inside
        ``engine.py`` and lets the caller drive at its own pace.
        """
        ...

    async def remove_image(self, image_id: str, *, force: bool = False) -> None: ...

    async def image_exists(self, reference: str) -> bool: ...

    async def list_volumes(self, *, labels: dict[str, str] | None = None) -> list[VolumeInfo]: ...

    async def create_volume(
        self, name: str, *, labels: dict[str, str] | None = None
    ) -> VolumeInfo: ...

    async def remove_volume(self, name: str, *, force: bool = False) -> None: ...

    # -- maintenance --------------------------------------------------------
    async def prune(self, resource: str) -> tuple[list[str], int]: ...
