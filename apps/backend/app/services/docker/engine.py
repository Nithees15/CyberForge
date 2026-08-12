# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Docker engine adapter backed by docker-py.

docker-py is synchronous, so every engine call is dispatched to the default
thread pool via :func:`asyncio.to_thread`. That keeps the event loop responsive
without pulling in an async Docker client (there is no mature one, and adding a
second HTTP stack would cost more idle memory than the thread pool does).

The ``docker`` package is imported lazily inside :meth:`_client` so an
installation with ``CYBERFORGE_DOCKER_ENABLED=false`` never pays its import cost.
"""

from __future__ import annotations

import asyncio
import io
import tarfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings, get_settings
from app.core.errors import DockerOperationError, DockerUnavailableError
from app.core.logging import get_logger
from app.services.docker.adapter import (
    BuildEvent,
    BuildSpec,
    ContainerInfo,
    ContainerSpec,
    ContainerStatsInfo,
    EngineInfo,
    ExecResult,
    ImageInfo,
    MountSpec,
    NetworkInfo,
    NetworkSpec,
    PortBinding,
    VolumeInfo,
)

logger = get_logger(__name__)

#: Cap on captured exec output, so a runaway command cannot exhaust memory.
MAX_EXEC_OUTPUT_BYTES = 1024 * 1024
MAX_LOG_LINES = 5000


def _parse_timestamp(value: Any) -> datetime | None:
    """Parse Docker's RFC3339-ish timestamps, which carry nanosecond precision."""
    if not value or not isinstance(value, str):
        return None
    if value.startswith("0001-01-01"):  # Docker's zero value
        return None
    text = value.replace("Z", "+00:00")
    # Python only accepts 6 fractional digits; Docker emits 9.
    if "." in text:
        head, _, tail = text.partition(".")
        digits = "".join(c for c in tail if c.isdigit())[:6]
        offset = tail[len(tail.rstrip("+-0123456789:")) :] if ("+" in tail or "-" in tail) else ""
        suffix = ""
        for marker in ("+", "-"):
            if marker in tail:
                suffix = marker + tail.split(marker, 1)[1]
                break
        text = f"{head}.{digits or '0'}{suffix or offset}"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class DockerEngineAdapter:
    """Live Docker adapter. Satisfies ``DockerAdapter``."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._client: Any = None
        self._available = False
        self._error: str | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------- internals
    @property
    def label_namespace(self) -> str:
        return self._settings.docker_label_namespace

    @property
    def managed_label(self) -> str:
        return f"{self.label_namespace}.managed"

    def base_labels(self, **extra: str) -> dict[str, str]:
        """Labels stamped on every object CyberForge creates.

        These are what make reconciliation and cleanup safe: CyberForge only
        ever mutates objects carrying its own namespace.
        """
        labels = {
            self.managed_label: "true",
            f"{self.label_namespace}.version": self._settings.version,
        }
        labels.update({f"{self.label_namespace}.{k}": v for k, v in extra.items() if v})
        return labels

    def _build_client(self) -> Any:
        import docker  # noqa: PLC0415 — lazy import keeps idle memory down

        return docker.DockerClient(
            base_url=self._settings.docker_host,
            timeout=self._settings.docker_timeout_seconds,
            version="auto",
        )

    async def _client_or_raise(self) -> Any:
        client = await self._ensure_client()
        if client is None:
            raise DockerUnavailableError(self._error or "The Docker engine is not reachable.")
        return client

    async def _ensure_client(self) -> Any:
        if self._client is not None:
            return self._client
        async with self._lock:
            if self._client is not None:
                return self._client
            try:
                client = await asyncio.to_thread(self._build_client)
                await asyncio.to_thread(client.ping)
            except Exception as exc:  # noqa: BLE001 — any failure means unavailable
                self._available = False
                self._error = str(exc)
                logger.warning(
                    "docker_connect_failed", error=str(exc), host=self._settings.docker_host
                )
                return None
            self._client = client
            self._available = True
            self._error = None
            logger.info("docker_connected", host=self._settings.docker_host)
            return client

    async def _call(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Run a blocking docker-py call off the event loop, mapping failures."""
        try:
            return await asyncio.to_thread(fn, *args, **kwargs)
        except DockerUnavailableError:
            raise
        except Exception as exc:
            message = getattr(exc, "explanation", None) or str(exc)
            name = type(exc).__name__
            if name in {"NotFound", "ImageNotFound"}:
                raise DockerOperationError(f"Docker resource not found: {message}") from exc
            if name in {"APIError", "DockerException", "ContainerError", "BuildError"}:
                raise DockerOperationError(f"Docker API error: {message}") from exc
            # Connection-level failures invalidate the cached client.
            self._client = None
            self._available = False
            self._error = message
            raise DockerUnavailableError(
                f"Lost connection to the Docker engine: {message}"
            ) from exc

    # ------------------------------------------------------------- lifecycle
    @property
    def available(self) -> bool:
        return self._available

    async def ping(self) -> bool:
        client = await self._ensure_client()
        if client is None:
            return False
        try:
            await asyncio.to_thread(client.ping)
            return True
        except Exception:  # noqa: BLE001
            self._client = None
            self._available = False
            return False

    async def info(self) -> EngineInfo:
        client = await self._ensure_client()
        if client is None:
            return EngineInfo(available=False, error=self._error)
        try:
            raw = await asyncio.to_thread(client.info)
            version = await asyncio.to_thread(client.version)
        except Exception as exc:  # noqa: BLE001
            self._client = None
            self._available = False
            return EngineInfo(available=False, error=str(exc))

        return EngineInfo(
            available=True,
            version=version.get("Version"),
            api_version=version.get("ApiVersion"),
            os=raw.get("OperatingSystem"),
            architecture=raw.get("Architecture"),
            kernel_version=raw.get("KernelVersion"),
            total_memory_bytes=raw.get("MemTotal"),
            cpus=raw.get("NCPU"),
            containers_total=raw.get("Containers", 0),
            containers_running=raw.get("ContainersRunning", 0),
            containers_paused=raw.get("ContainersPaused", 0),
            containers_stopped=raw.get("ContainersStopped", 0),
            images_total=raw.get("Images", 0),
        )

    async def close(self) -> None:
        if self._client is not None:
            client, self._client = self._client, None
            try:
                await asyncio.to_thread(client.close)
            except Exception as exc:  # noqa: BLE001 — shutdown must never raise
                # Logged rather than swallowed silently: a close failure is
                # harmless at this point but worth seeing when debugging a
                # hung shutdown.
                logger.debug("docker_client_close_failed", error=str(exc))

    # ------------------------------------------------------------ conversion
    def _to_container_info(self, container: Any) -> ContainerInfo:
        attrs: dict[str, Any] = container.attrs or {}
        config = attrs.get("Config") or {}
        state = attrs.get("State") or {}
        host_config = attrs.get("HostConfig") or {}
        net_settings = attrs.get("NetworkSettings") or {}

        ports: list[PortBinding] = []
        for port_key, bindings in (net_settings.get("Ports") or {}).items():
            port_str, _, protocol = port_key.partition("/")
            try:
                container_port = int(port_str)
            except ValueError:
                continue
            if bindings:
                for binding in bindings:
                    host_port = binding.get("HostPort")
                    ports.append(
                        PortBinding(
                            container_port=container_port,
                            protocol=protocol or "tcp",
                            host_port=int(host_port) if host_port else None,
                            host_ip=binding.get("HostIp") or None,
                        )
                    )
            else:
                ports.append(PortBinding(container_port=container_port, protocol=protocol or "tcp"))

        mounts = [
            MountSpec(
                source=m.get("Source") or m.get("Name") or "",
                target=m.get("Destination", ""),
                type=m.get("Type", "volume"),
                read_only=not m.get("RW", True),
            )
            for m in (attrs.get("Mounts") or [])
        ]

        environment: dict[str, str] = {}
        for item in config.get("Env") or []:
            key, _, value = str(item).partition("=")
            environment[key] = value

        command = config.get("Cmd")
        entrypoint = config.get("Entrypoint")
        health = (state.get("Health") or {}).get("Status")

        return ContainerInfo(
            id=container.id,
            name=(container.name or "").lstrip("/"),
            image=(
                config.get("Image")
                or (
                    container.image.tags[0]
                    if getattr(container, "image", None) and container.image.tags
                    else ""
                )
                or ""
            ),
            image_id=attrs.get("Image"),
            state=state.get("Status", container.status or "unknown"),
            status=container.status or state.get("Status", "unknown"),
            health=health,
            created_at=_parse_timestamp(attrs.get("Created")),
            started_at=_parse_timestamp(state.get("StartedAt")),
            finished_at=_parse_timestamp(state.get("FinishedAt")),
            exit_code=state.get("ExitCode"),
            restart_count=attrs.get("RestartCount", 0),
            labels=config.get("Labels") or {},
            networks=list((net_settings.get("Networks") or {}).keys()),
            ports=ports,
            mounts=mounts,
            command=" ".join(command) if isinstance(command, list) else command,
            entrypoint=" ".join(entrypoint) if isinstance(entrypoint, list) else entrypoint,
            working_dir=config.get("WorkingDir") or None,
            user=config.get("User") or None,
            environment=environment,
            restart_policy=(host_config.get("RestartPolicy") or {}).get("Name"),
            platform=attrs.get("Platform"),
            resource_limits={
                "nano_cpus": host_config.get("NanoCpus"),
                "memory_bytes": host_config.get("Memory"),
                "cpu_shares": host_config.get("CpuShares"),
                "pids_limit": host_config.get("PidsLimit"),
            },
            network_settings={
                name: {
                    "ip_address": data.get("IPAddress"),
                    "gateway": data.get("Gateway"),
                    "mac_address": data.get("MacAddress"),
                    "aliases": data.get("Aliases") or [],
                }
                for name, data in (net_settings.get("Networks") or {}).items()
            },
        )

    def _to_network_info(self, network: Any) -> NetworkInfo:
        attrs: dict[str, Any] = network.attrs or {}
        ipam_configs = (attrs.get("IPAM") or {}).get("Config") or [{}]
        first = ipam_configs[0] if ipam_configs else {}
        containers = [
            {
                "id": cid,
                "name": data.get("Name"),
                "ipv4_address": data.get("IPv4Address"),
                "mac_address": data.get("MacAddress"),
            }
            for cid, data in (attrs.get("Containers") or {}).items()
        ]
        return NetworkInfo(
            id=network.id,
            name=network.name,
            driver=attrs.get("Driver", "bridge"),
            scope=attrs.get("Scope", "local"),
            internal=bool(attrs.get("Internal", False)),
            attachable=bool(attrs.get("Attachable", False)),
            enable_ipv6=bool(attrs.get("EnableIPv6", False)),
            subnet=first.get("Subnet"),
            gateway=first.get("Gateway"),
            labels=attrs.get("Labels") or {},
            containers=containers,
            created_at=_parse_timestamp(attrs.get("Created")),
        )

    def _to_image_info(self, image: Any) -> ImageInfo:
        attrs: dict[str, Any] = image.attrs or {}
        return ImageInfo(
            id=image.id,
            tags=list(image.tags or []),
            size_bytes=attrs.get("Size", 0),
            created_at=_parse_timestamp(attrs.get("Created")),
            architecture=attrs.get("Architecture"),
            os=attrs.get("Os"),
            labels=(attrs.get("Config") or {}).get("Labels") or {},
        )

    def _to_volume_info(self, volume: Any) -> VolumeInfo:
        attrs: dict[str, Any] = volume.attrs or {}
        usage = attrs.get("UsageData") or {}
        return VolumeInfo(
            name=volume.name,
            driver=attrs.get("Driver", "local"),
            mountpoint=attrs.get("Mountpoint"),
            created_at=_parse_timestamp(attrs.get("CreatedAt")),
            labels=attrs.get("Labels") or {},
            scope=attrs.get("Scope", "local"),
            size_bytes=usage.get("Size") if usage.get("Size", -1) >= 0 else None,
        )

    # ------------------------------------------------------------ containers
    async def list_containers(
        self, *, all_containers: bool = True, labels: dict[str, str] | None = None
    ) -> list[ContainerInfo]:
        client = await self._ensure_client()
        if client is None:
            return []
        filters: dict[str, Any] = {}
        if labels:
            filters["label"] = [f"{k}={v}" for k, v in labels.items()]
        try:
            containers = await asyncio.to_thread(
                client.containers.list, all=all_containers, filters=filters or None
            )
        except Exception as exc:  # noqa: BLE001 — reads degrade, they don't raise
            logger.warning("docker_list_containers_failed", error=str(exc))
            return []
        return [self._to_container_info(c) for c in containers]

    async def get_container(self, container_id: str) -> ContainerInfo | None:
        client = await self._ensure_client()
        if client is None:
            return None
        try:
            container = await asyncio.to_thread(client.containers.get, container_id)
        except Exception:  # noqa: BLE001 — not found is a normal outcome
            return None
        return self._to_container_info(container)

    def _host_config_kwargs(self, spec: ContainerSpec) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if spec.cpu_limit:
            kwargs["nano_cpus"] = int(spec.cpu_limit * 1_000_000_000)
        if spec.memory_limit_mb:
            kwargs["mem_limit"] = f"{spec.memory_limit_mb}m"
        if spec.restart_policy and spec.restart_policy != "no":
            policy: dict[str, Any] = {"Name": spec.restart_policy}
            if spec.restart_policy == "on-failure":
                policy["MaximumRetryCount"] = 3
            kwargs["restart_policy"] = policy
        if spec.cap_add:
            kwargs["cap_add"] = spec.cap_add
        if spec.cap_drop:
            kwargs["cap_drop"] = spec.cap_drop
        if spec.privileged:
            kwargs["privileged"] = True
        return kwargs

    async def create_container(self, spec: ContainerSpec) -> ContainerInfo:
        client = await self._client_or_raise()

        ports: dict[str, Any] = {}
        for binding in spec.ports:
            key = f"{binding.container_port}/{binding.protocol}"
            ports[key] = binding.host_port if binding.host_port else None

        volumes: dict[str, dict[str, str]] = {}
        for mount in spec.mounts:
            volumes[mount.source] = {
                "bind": mount.target,
                "mode": "ro" if mount.read_only else "rw",
            }

        # Attach to the first network at creation time; the rest are connected
        # afterwards, because Docker only accepts one network in `create`.
        primary_network = spec.networks[0] if spec.networks else None

        container = await self._call(
            client.containers.create,
            image=spec.image,
            name=spec.name,
            command=spec.command,
            entrypoint=spec.entrypoint,
            environment=spec.environment or None,
            ports=ports or None,
            volumes=volumes or None,
            labels=spec.labels or None,
            working_dir=spec.working_dir,
            user=spec.user or None,
            hostname=spec.hostname or spec.name,
            network=primary_network,
            healthcheck=spec.healthcheck or None,
            detach=True,
            **self._host_config_kwargs(spec),
        )

        for network_name in spec.networks[1:]:
            try:
                network = await self._call(client.networks.get, network_name)
                await self._call(network.connect, container.id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "docker_secondary_network_attach_failed",
                    container=spec.name,
                    network=network_name,
                    error=str(exc),
                )

        await asyncio.to_thread(container.reload)
        return self._to_container_info(container)

    async def _container(self, container_id: str) -> Any:
        client = await self._client_or_raise()
        return await self._call(client.containers.get, container_id)

    async def start_container(self, container_id: str) -> None:
        container = await self._container(container_id)
        await self._call(container.start)

    async def stop_container(self, container_id: str, *, timeout: int = 10) -> None:
        container = await self._container(container_id)
        await self._call(container.stop, timeout=timeout)

    async def restart_container(self, container_id: str, *, timeout: int = 10) -> None:
        container = await self._container(container_id)
        await self._call(container.restart, timeout=timeout)

    async def pause_container(self, container_id: str) -> None:
        container = await self._container(container_id)
        await self._call(container.pause)

    async def unpause_container(self, container_id: str) -> None:
        container = await self._container(container_id)
        await self._call(container.unpause)

    async def remove_container(
        self, container_id: str, *, force: bool = False, volumes: bool = False
    ) -> None:
        container = await self._container(container_id)
        await self._call(container.remove, force=force, v=volumes)

    async def container_logs(
        self,
        container_id: str,
        *,
        tail: int = 200,
        since: datetime | None = None,
        timestamps: bool = False,
    ) -> list[str]:
        client = await self._ensure_client()
        if client is None:
            return []
        try:
            container = await asyncio.to_thread(client.containers.get, container_id)
            raw = await asyncio.to_thread(
                container.logs,
                tail=min(tail, MAX_LOG_LINES),
                since=since,
                timestamps=timestamps,
                stdout=True,
                stderr=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("docker_logs_failed", container=container_id, error=str(exc))
            return []
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        return text.splitlines()[-MAX_LOG_LINES:]

    async def container_stats(self, container_id: str) -> ContainerStatsInfo | None:
        client = await self._ensure_client()
        if client is None:
            return None
        try:
            container = await asyncio.to_thread(client.containers.get, container_id)
            raw = await asyncio.to_thread(container.stats, stream=False)
        except Exception:  # noqa: BLE001
            return None
        return self._parse_stats(container_id, container.name, raw)

    @staticmethod
    def _parse_stats(container_id: str, name: str, raw: dict[str, Any]) -> ContainerStatsInfo:
        """Convert Docker's cumulative counters into a usable percentage.

        Docker reports totals, not rates; CPU percent is the delta between the
        current and previous readings, normalised by the number of online CPUs.
        """
        cpu_stats = raw.get("cpu_stats") or {}
        pre_cpu = raw.get("precpu_stats") or {}
        cpu_usage = (cpu_stats.get("cpu_usage") or {}).get("total_usage", 0)
        pre_usage = (pre_cpu.get("cpu_usage") or {}).get("total_usage", 0)
        system_usage = cpu_stats.get("system_cpu_usage", 0)
        pre_system = pre_cpu.get("system_cpu_usage", 0)
        online_cpus = (
            cpu_stats.get("online_cpus")
            or len((cpu_stats.get("cpu_usage") or {}).get("percpu_usage") or [])
            or 1
        )

        cpu_percent = 0.0
        cpu_delta = cpu_usage - pre_usage
        system_delta = system_usage - pre_system
        if cpu_delta > 0 and system_delta > 0:
            cpu_percent = (cpu_delta / system_delta) * online_cpus * 100.0

        memory_stats = raw.get("memory_stats") or {}
        memory_usage = memory_stats.get("usage", 0)
        # `cache` is page cache, not the container's working set — subtract it
        # so the figure matches what `docker stats` displays.
        cache = (memory_stats.get("stats") or {}).get("cache", 0)
        memory_used = max(memory_usage - cache, 0)
        memory_limit = memory_stats.get("limit", 0)
        memory_percent = (memory_used / memory_limit * 100.0) if memory_limit else 0.0

        rx = tx = 0
        for interface in (raw.get("networks") or {}).values():
            rx += interface.get("rx_bytes", 0)
            tx += interface.get("tx_bytes", 0)

        read_bytes = write_bytes = 0
        for entry in (raw.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []:
            op = str(entry.get("op", "")).lower()
            if op == "read":
                read_bytes += entry.get("value", 0)
            elif op == "write":
                write_bytes += entry.get("value", 0)

        return ContainerStatsInfo(
            container_id=container_id,
            name=(name or "").lstrip("/"),
            cpu_percent=round(cpu_percent, 2),
            memory_usage_bytes=memory_used,
            memory_limit_bytes=memory_limit,
            memory_percent=round(memory_percent, 2),
            network_rx_bytes=rx,
            network_tx_bytes=tx,
            block_read_bytes=read_bytes,
            block_write_bytes=write_bytes,
            pids=(raw.get("pids_stats") or {}).get("current", 0),
        )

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
        """Run a single non-interactive command (ADR-0023).

        stdout and stderr are captured separately and both are truncated to
        :data:`MAX_EXEC_OUTPUT_BYTES`.
        """
        container = await self._container(container_id)
        started = asyncio.get_running_loop().time()

        def _run() -> tuple[int, bytes, bytes]:
            result = container.exec_run(
                cmd=command,
                workdir=workdir,
                user=user or "",
                environment=environment or None,
                demux=True,
                tty=False,
            )
            stdout, stderr = (
                result.output if isinstance(result.output, tuple) else (result.output, b"")
            )
            return result.exit_code, stdout or b"", stderr or b""

        try:
            exit_code, stdout_bytes, stderr_bytes = await asyncio.wait_for(
                asyncio.to_thread(_run), timeout=timeout
            )
        except TimeoutError as exc:
            raise DockerOperationError(
                f"Command did not complete within {timeout}s and was abandoned"
            ) from exc

        truncated = (
            len(stdout_bytes) > MAX_EXEC_OUTPUT_BYTES or len(stderr_bytes) > MAX_EXEC_OUTPUT_BYTES
        )
        duration_ms = int((asyncio.get_running_loop().time() - started) * 1000)
        return ExecResult(
            exit_code=exit_code if exit_code is not None else -1,
            stdout=stdout_bytes[:MAX_EXEC_OUTPUT_BYTES].decode("utf-8", errors="replace"),
            stderr=stderr_bytes[:MAX_EXEC_OUTPUT_BYTES].decode("utf-8", errors="replace"),
            duration_ms=duration_ms,
            truncated=truncated,
        )

    # -------------------------------------------------------------- terminals
    async def exec_start_interactive(
        self,
        container_id: str,
        command: list[str],
        *,
        rows: int = 24,
        cols: int = 80,
        user: str | None = None,
        workdir: str | None = None,
    ) -> _DockerExecSession:
        """Open a pty in a container.

        docker-py's `exec_start(socket=True)` hands back a raw, blocking socket.
        Every awkward part of that — blocking reads on a thread, the two
        different attribute names docker-py uses for the underlying socket
        depending on transport, and close semantics — lives here rather than
        leaking upward (ADR-0008).
        """
        client = await self._client_or_raise()

        handle = await self._call(
            client.api.exec_create,
            container_id,
            command,
            stdin=True,
            tty=True,
            user=user or "",
            workdir=workdir,
        )
        raw = await self._call(client.api.exec_start, handle["Id"], tty=True, socket=True)

        session = _DockerExecSession(client, handle["Id"], raw)
        await session.resize(rows=rows, cols=cols)
        return session

    # -------------------------------------------------------------- archives
    async def get_archive(self, container_id: str, path: str, *, max_bytes: int) -> bytes:
        """Read ``path`` out of a container as an uncompressed tar archive."""
        container = await self._container(container_id)

        def _read() -> bytes:
            stream, _stat = container.get_archive(path)
            chunks: list[bytes] = []
            total = 0
            for chunk in stream:
                total += len(chunk)
                if total > max_bytes:
                    # Abandoned mid-stream on purpose. Keeping the partial bytes
                    # would produce a truncated tar that restores as silent data
                    # loss, which is worse than refusing.
                    raise DockerOperationError(
                        f"'{path}' exceeds the {max_bytes // (1024 * 1024)} MiB capture limit "
                        "and was not captured. Raise CYBERFORGE_SNAPSHOT_MAX_VOLUME_BYTES or "
                        "exclude this volume."
                    )
                chunks.append(chunk)
            return b"".join(chunks)

        return await asyncio.to_thread(_read)

    async def put_archive(self, container_id: str, path: str, data: bytes) -> None:
        """Unpack a tar archive into ``path`` inside a container."""
        container = await self._container(container_id)

        def _write() -> None:
            # docker-py returns False rather than raising when the destination
            # does not exist, which would otherwise be a silent no-op.
            if not container.put_archive(path, data):
                raise DockerOperationError(
                    f"Docker refused to unpack an archive into '{path}'. "
                    "The path must already exist inside the container."
                )

        await asyncio.to_thread(_write)

    # -------------------------------------------------------------- networks
    async def list_networks(self, *, labels: dict[str, str] | None = None) -> list[NetworkInfo]:
        client = await self._ensure_client()
        if client is None:
            return []
        filters: dict[str, Any] = {}
        if labels:
            filters["label"] = [f"{k}={v}" for k, v in labels.items()]
        try:
            networks = await asyncio.to_thread(client.networks.list, filters=filters or None)
            # `list` returns sparse objects; reload to populate IPAM + containers.
            for network in networks:
                await asyncio.to_thread(network.reload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("docker_list_networks_failed", error=str(exc))
            return []
        return [self._to_network_info(n) for n in networks]

    async def get_network(self, network_id: str) -> NetworkInfo | None:
        client = await self._ensure_client()
        if client is None:
            return None
        try:
            network = await asyncio.to_thread(client.networks.get, network_id)
            await asyncio.to_thread(network.reload)
        except Exception:  # noqa: BLE001
            return None
        return self._to_network_info(network)

    async def create_network(self, spec: NetworkSpec) -> NetworkInfo:
        import docker.types  # noqa: PLC0415

        client = await self._client_or_raise()
        ipam = None
        if spec.subnet:
            pool = docker.types.IPAMPool(
                subnet=spec.subnet, gateway=spec.gateway, iprange=spec.ip_range
            )
            ipam = docker.types.IPAMConfig(pool_configs=[pool])

        network = await self._call(
            client.networks.create,
            name=spec.name,
            driver=spec.driver,
            internal=spec.internal,
            attachable=spec.attachable,
            enable_ipv6=spec.enable_ipv6,
            ipam=ipam,
            labels=spec.labels or None,
            options=spec.options or None,
            check_duplicate=True,
        )
        await asyncio.to_thread(network.reload)
        return self._to_network_info(network)

    async def remove_network(self, network_id: str) -> None:
        client = await self._client_or_raise()
        network = await self._call(client.networks.get, network_id)
        await self._call(network.remove)

    async def connect_container(
        self, network_id: str, container_id: str, *, aliases: list[str] | None = None
    ) -> None:
        client = await self._client_or_raise()
        network = await self._call(client.networks.get, network_id)
        await self._call(network.connect, container_id, aliases=aliases)

    async def disconnect_container(
        self, network_id: str, container_id: str, *, force: bool = False
    ) -> None:
        client = await self._client_or_raise()
        network = await self._call(client.networks.get, network_id)
        await self._call(network.disconnect, container_id, force=force)

    # ------------------------------------------------------ images & volumes
    async def list_images(self) -> list[ImageInfo]:
        client = await self._ensure_client()
        if client is None:
            return []
        try:
            images = await asyncio.to_thread(client.images.list)
        except Exception as exc:  # noqa: BLE001
            logger.warning("docker_list_images_failed", error=str(exc))
            return []
        return [self._to_image_info(i) for i in images]

    async def pull_image(self, reference: str) -> ImageInfo:
        client = await self._client_or_raise()
        image = await self._call(client.images.pull, reference)
        if isinstance(image, list):  # pulling a bare repo returns every tag
            image = image[0]
        return self._to_image_info(image)

    async def build_image(self, spec: BuildSpec) -> AsyncIterator[BuildEvent]:
        """Build an image from an inline Dockerfile, streaming progress.

        docker-py's `build(decode=True)` returns a *blocking* iterator. Draining
        it on the event loop would stall every other request for the length of
        the build, so it is drained on a worker thread which hands chunks over a
        bounded queue. Bounded on purpose: a `RUN` that emits faster than the
        consumer writes must slow the producer down, not accumulate in memory.
        """
        client = await self._client_or_raise()
        context = _build_context_tar(spec)
        queue: asyncio.Queue[BuildEvent | None] = asyncio.Queue(maxsize=256)
        loop = asyncio.get_running_loop()

        def _drain() -> None:
            try:
                stream = client.api.build(
                    fileobj=context,
                    custom_context=True,
                    tag=spec.reference,
                    buildargs=spec.build_args or None,
                    labels=spec.labels or None,
                    rm=True,
                    forcerm=True,
                    decode=True,
                    # `pull=False`: a build that silently re-pulls its base
                    # image mid-exercise changes what the learner is attacking.
                    pull=False,
                    nocache=False,
                )
                for chunk in stream:
                    event = _to_build_event(chunk)
                    if event is not None:
                        # `run_coroutine_threadsafe(...).result()` blocks this
                        # thread when the queue is full, which is the
                        # backpressure. `call_soon_threadsafe(put_nowait)` would
                        # raise QueueFull and drop log lines instead.
                        asyncio.run_coroutine_threadsafe(queue.put(event), loop).result()
            except Exception as exc:  # noqa: BLE001 — reported as a build event
                asyncio.run_coroutine_threadsafe(
                    queue.put(BuildEvent(error=str(exc))), loop
                ).result()
            finally:
                asyncio.run_coroutine_threadsafe(queue.put(None), loop).result()

        worker = asyncio.get_running_loop().run_in_executor(None, _drain)
        try:
            while True:
                event = await asyncio.wait_for(queue.get(), timeout=spec.timeout_seconds)
                if event is None:
                    break
                yield event
        except TimeoutError:
            yield BuildEvent(
                error=(
                    f"The build produced no output for {spec.timeout_seconds}s and was "
                    "abandoned. The daemon may still be working; check `docker images`."
                )
            )
        finally:
            # The daemon keeps building even after we stop reading, so this is
            # about not leaking the thread, not about cancelling the build.
            worker.cancel()

    async def remove_image(self, image_id: str, *, force: bool = False) -> None:
        client = await self._client_or_raise()
        await self._call(client.images.remove, image_id, force=force)

    async def image_exists(self, reference: str) -> bool:
        client = await self._ensure_client()
        if client is None:
            return False
        try:
            await asyncio.to_thread(client.images.get, reference)
            return True
        except Exception:  # noqa: BLE001
            return False

    async def list_volumes(self, *, labels: dict[str, str] | None = None) -> list[VolumeInfo]:
        client = await self._ensure_client()
        if client is None:
            return []
        filters: dict[str, Any] = {}
        if labels:
            filters["label"] = [f"{k}={v}" for k, v in labels.items()]
        try:
            volumes = await asyncio.to_thread(client.volumes.list, filters=filters or None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("docker_list_volumes_failed", error=str(exc))
            return []
        return [self._to_volume_info(v) for v in volumes]

    async def create_volume(self, name: str, *, labels: dict[str, str] | None = None) -> VolumeInfo:
        client = await self._client_or_raise()
        volume = await self._call(client.volumes.create, name=name, labels=labels or None)
        return self._to_volume_info(volume)

    async def remove_volume(self, name: str, *, force: bool = False) -> None:
        client = await self._client_or_raise()
        volume = await self._call(client.volumes.get, name)
        await self._call(volume.remove, force=force)

    # ----------------------------------------------------------- maintenance
    async def prune(self, resource: str) -> tuple[list[str], int]:
        """Reclaim space. Only ever prunes *unused* objects.

        Note this is engine-wide, not CyberForge-scoped — Docker's prune API has
        no label filter for every resource type. The API layer restricts this to
        administrators and audits it.
        """
        client = await self._client_or_raise()
        pruners = {
            "containers": (client.containers.prune, "ContainersDeleted"),
            "images": (client.images.prune, "ImagesDeleted"),
            "volumes": (client.volumes.prune, "VolumesDeleted"),
            "networks": (client.networks.prune, "NetworksDeleted"),
        }
        if resource not in pruners:
            raise DockerOperationError(
                f"Unknown prune target '{resource}'. Expected one of: {', '.join(pruners)}"
            )
        prune_fn, key = pruners[resource]
        result = await self._call(prune_fn)
        deleted_raw = result.get(key) or []
        deleted = [
            str(item.get("Deleted") or item.get("Untagged") or item)
            if isinstance(item, dict)
            else str(item)
            for item in deleted_raw
        ]
        return deleted, int(result.get("SpaceReclaimed", 0) or 0)


# --------------------------------------------------------------- build helpers
#
# Pure functions, deliberately module level rather than methods: they are the
# fiddly part of building and they unit-test with no engine at all.


def _build_context_tar(spec: BuildSpec) -> io.BytesIO:
    """Synthesise the build context from the Dockerfile and inline files.

    Every entry gets an explicit ``mtime`` and mode. Without them tarfile uses
    the current time, so the same inputs produce a different context each build
    and the daemon's layer cache never hits — turning every rebuild into a full
    one.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        _add_file(archive, "Dockerfile", spec.dockerfile)
        for entry in spec.files:
            _add_file(archive, entry["path"], entry.get("content", ""))
    buffer.seek(0)
    return buffer


def _add_file(archive: tarfile.TarFile, path: str, content: str) -> None:
    payload = content.encode("utf-8")
    info = tarfile.TarInfo(path)
    info.size = len(payload)
    info.mode = 0o644
    info.mtime = 0  # see `_build_context_tar` — determinism, for the layer cache
    archive.addfile(info, io.BytesIO(payload))


def _to_build_event(chunk: dict[str, Any]) -> BuildEvent | None:
    """Translate one decoded daemon message into a `BuildEvent`.

    The daemon reports a failed `RUN` as an ``errorDetail`` message *and* exits
    the stream normally — there is no exception to catch. Missing that is how a
    failed build gets recorded as a success with a confusing log.
    """
    if not isinstance(chunk, dict):
        return None

    error = chunk.get("error") or (chunk.get("errorDetail") or {}).get("message")
    if error:
        return BuildEvent(error=str(error))

    # The final message of a successful build. `aux.ID` is the image id.
    aux = chunk.get("aux")
    if isinstance(aux, dict) and aux.get("ID"):
        return BuildEvent(image_id=str(aux["ID"]))

    stream = chunk.get("stream") or chunk.get("status")
    if stream:
        return BuildEvent(stream=str(stream))
    return None


class _DockerExecSession:
    """A live pty, wrapped so callers never touch docker-py's raw socket.

    Satisfies :class:`~app.services.docker.adapter.ExecSession`.
    """

    def __init__(self, client: Any, exec_id: str, raw: Any) -> None:
        self._client = client
        self._exec_id = exec_id
        self._raw = raw
        # docker-py returns different wrapper types depending on transport:
        # a `SocketIO` over a unix socket, an `NpipeSocket` on Windows, and
        # sometimes a bare socket. `_sock` is the underlying one where it
        # exists. Getting this wrong reads zero bytes forever, which looks
        # exactly like a container producing no output.
        self._socket = getattr(raw, "_sock", raw)
        self._closed = False

    async def read(self, timeout: float | None = None) -> bytes:
        """Next chunk of output. Empty bytes means the pty closed."""
        if self._closed:
            return b""

        def _recv() -> bytes:
            try:
                return bytes(self._socket.recv(4096))
            except OSError:
                # The container exited or the socket was closed under us. Both
                # mean "no more output", which is the same as a clean EOF here.
                return b""

        try:
            return await asyncio.wait_for(asyncio.to_thread(_recv), timeout=timeout)
        except TimeoutError:
            # Not an error: the user is simply not typing. The caller loops.
            return b""

    async def write(self, data: bytes) -> None:
        if self._closed:
            return

        def _send() -> None:
            self._socket.sendall(data)

        await asyncio.to_thread(_send)

    async def resize(self, *, rows: int, cols: int) -> None:
        """Tell the pty its geometry.

        Skipped silently on failure: a resize racing a container exit is
        routine, and turning that into an error would kill a session that is
        already over for a reason the user does not need explained.
        """
        try:
            await asyncio.to_thread(
                self._client.api.exec_resize, self._exec_id, height=rows, width=cols
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("exec_resize_failed", exec_id=self._exec_id, error=str(exc))

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True

        def _shutdown() -> None:
            for closer in (getattr(self._raw, "close", None), getattr(self._socket, "close", None)):
                if closer is None:
                    continue
                try:
                    closer()
                except Exception:  # noqa: BLE001, S110 — already closing
                    pass

        await asyncio.to_thread(_shutdown)
