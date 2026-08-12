# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Lab lifecycle orchestration: start, stop, sleep, resume, archive.

This is the only module that translates a lab definition into Docker objects.
Every operation:

1. Validates the transition against the state machine (ADR-0012).
2. Performs the Docker work, tolerating partial failure.
3. Persists the resulting state and records audit + activity entries.

Sleep is implemented as ``docker pause`` and stop as ``docker stop`` (ADR-0011),
which is the distinction that makes "sleeping labs" useful: pausing frees CPU
while preserving in-container state, stopping frees RAM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import (
    ConflictError,
    DockerOperationError,
    DockerUnavailableError,
    ServiceUnavailableError,
)
from app.core.logging import get_logger
from app.core.metrics import record_lab_operation
from app.db.base import utcnow
from app.models.enums import (
    AuditAction,
    LabAction,
    LabStatus,
    NotificationCategory,
    NotificationLevel,
    ServiceState,
)
from app.models.lab import Lab
from app.models.lab import LabService as LabServiceModel
from app.models.network import Network
from app.models.user import User
from app.repositories.infrastructure import NetworkRepository
from app.repositories.lab import LabRepository, LabServiceRepository
from app.services import lab_state
from app.services.audit_service import EventRecorder, RequestContext
from app.services.docker import (
    ContainerSpec,
    DockerAdapter,
    MountSpec,
    NetworkSpec,
    PortBinding,
    get_docker,
)
from app.services.resource_monitor import ResourceMonitor, get_resource_monitor

logger = get_logger(__name__)

#: Docker object names must match this; lab slugs and service names are already
#: constrained by their schemas, but the composed name is re-checked here.
_DOCKER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]+$")

#: Docker state string -> CyberForge ServiceState.
_STATE_MAP = {
    "created": ServiceState.CREATED,
    "running": ServiceState.RUNNING,
    "paused": ServiceState.PAUSED,
    "restarting": ServiceState.RESTARTING,
    "exited": ServiceState.EXITED,
    "dead": ServiceState.DEAD,
    "removing": ServiceState.REMOVING,
}


@dataclass(slots=True)
class OperationResult:
    """Outcome of a lifecycle operation, including per-service detail.

    Partial success is a real outcome — three of four containers starting is
    materially different from total failure, and the UI shows which one failed.
    """

    lab_id: str
    action: str
    status: str
    succeeded: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    message: str = ""

    @property
    def ok(self) -> bool:
        return not self.failed

    def to_dict(self) -> dict[str, Any]:
        return {
            "lab_id": self.lab_id,
            "action": self.action,
            "status": self.status,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "message": self.message,
            "partial": bool(self.succeeded and self.failed),
        }


class LabLifecycleService:
    """Drives labs between states and reconciles them with Docker."""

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
        self.services = LabServiceRepository(session)
        self.networks = NetworkRepository(session)
        self.events = EventRecorder(session)

    # ------------------------------------------------------------- naming --
    def _container_name(self, lab: Lab, service: LabServiceModel) -> str:
        name = f"cyberforge-{lab.slug}-{service.name}"[:63]
        if not _DOCKER_NAME_RE.match(name):
            raise ConflictError(
                f"Cannot derive a valid container name from lab '{lab.slug}' "
                f"and service '{service.name}'"
            )
        return name

    def _network_name(self, lab: Lab, network_name: str) -> str:
        return f"cyberforge-{lab.slug}-{network_name}"[:63]

    def _labels(self, lab: Lab, service: LabServiceModel | None = None) -> dict[str, str]:
        namespace = self.settings.docker_label_namespace
        labels = {
            f"{namespace}.managed": "true",
            f"{namespace}.lab.id": str(lab.id),
            f"{namespace}.lab.slug": lab.slug,
            f"{namespace}.version": self.settings.version,
        }
        if service is not None:
            labels[f"{namespace}.service.id"] = str(service.id)
            labels[f"{namespace}.service.name"] = service.name
        return labels

    # --------------------------------------------------------- preconditions
    def _require_docker(self) -> None:
        if not self.docker.available:
            raise DockerUnavailableError(
                "This operation requires a running Docker engine. The lab definition is "
                "unchanged; start Docker and try again."
            )

    async def _check_capacity(self, lab: Lab) -> None:
        """Refuse to start a lab that the host cannot accommodate."""
        availability = await self.monitor.availability()
        if not availability["can_start_lab"]:
            raise ServiceUnavailableError(
                availability.get("reason") or "Insufficient host resources to start this lab",
                code="insufficient_resources",
            )
        required_mb = lab.memory_limit_mb or sum(
            service.memory_limit_mb or 0 for service in lab.services
        )
        if required_mb and required_mb > availability["memory_available_mb"]:
            raise ServiceUnavailableError(
                f"Lab '{lab.name}' requests {required_mb} MB but only "
                f"{availability['memory_available_mb']} MB is available.",
                code="insufficient_resources",
            )

    # ------------------------------------------------------------- networks
    def _declared_network(self, lab: Lab, local_name: str) -> dict[str, Any]:
        """The lab's declaration for a network, or the safe default.

        Isolated (``internal``) is the default because that is the right posture
        for a security lab. A lab that needs a service reachable from the host
        must say so explicitly — and *must*, because published ports on an
        internal Docker network are silently unreachable.
        """
        for entry in lab.networks_spec or []:
            if isinstance(entry, dict) and entry.get("name") == local_name:
                return entry
        return {"name": local_name, "internal": True}

    def _requires_routed_network(self, lab: Lab, local_name: str) -> bool:
        """True when a service on this network publishes a host port.

        Docker accepts a port mapping on an internal network and then never
        routes it: the container starts, the lab reports ``running``, and the
        port does nothing. Detecting the combination lets us fail loudly with an
        explanation instead of shipping a lab that quietly does not work.
        """
        for service in lab.services:
            attached = service.networks or ["default"]
            if local_name not in attached:
                continue
            if any(port.get("host") for port in (service.ports or [])):
                return True
        return False

    async def _ensure_networks(self, lab: Lab) -> dict[str, str]:
        """Create the Docker networks a lab's services reference.

        Returns a mapping of the lab-local network name to the real Docker
        network name. Services that declare no network are attached to an
        automatically-created, isolated default network — the safe behaviour
        for a security lab.
        """
        declared: set[str] = set()
        for service in lab.services:
            declared.update(service.networks)
        if not declared:
            declared.add("default")

        mapping: dict[str, str] = {}
        for local_name in sorted(declared):
            docker_name = self._network_name(lab, local_name)
            record = await self.networks.get_by_name(docker_name)
            declaration = self._declared_network(lab, local_name)

            # An explicit lab declaration wins; then an existing network record;
            # then the isolated default.
            if "internal" in declaration:
                internal = bool(declaration["internal"])
            elif record is not None:
                internal = record.internal
            else:
                internal = True

            if internal and self._requires_routed_network(lab, local_name):
                raise ConflictError(
                    f"Network '{local_name}' is isolated, but a service on it publishes a host "
                    "port. Docker silently drops published ports on an internal network, so the "
                    "port would never be reachable. Declare the network as routed "
                    f'(networks: [{{"name": "{local_name}", "internal": false}}]) or remove the '
                    "host port.",
                    code="isolated_network_publishes_port",
                    extra={"network": local_name, "lab_id": str(lab.id)},
                )

            existing = await self.docker.get_network(docker_name)
            if existing is not None and existing.internal != internal:
                # The declaration changed since the network was created. Reusing
                # it regardless is how the port trap gets defeated: the guard
                # above checks the *declaration*, sees `internal: false`, and
                # lets the start proceed — while the real network is still
                # internal and Docker silently drops the published port. The
                # lab then reports `running` and the port answers nothing, which
                # is exactly the outcome the guard exists to prevent.
                #
                # Recreating is safe here because the name is lab-scoped and the
                # lab's containers are recreated on start. If something is still
                # attached, say so rather than continue with a network that
                # contradicts the declaration.
                try:
                    await self.docker.remove_network(existing.id)
                except DockerOperationError as exc:
                    raise ConflictError(
                        f"Network '{local_name}' exists as "
                        f"{'isolated' if existing.internal else 'routed'} but the lab now "
                        f"declares it {'isolated' if internal else 'routed'}, and it could "
                        "not be recreated because something is still attached to it. Stop "
                        "everything using it, or remove it under Networks, then start again.",
                        code="network_declaration_conflict",
                        extra={"network": local_name, "lab_id": str(lab.id)},
                    ) from exc
                logger.info(
                    "lab_network_recreated",
                    lab_id=str(lab.id),
                    network=local_name,
                    was_internal=existing.internal,
                    now_internal=internal,
                )
                existing = None

            if existing is not None:
                mapping[local_name] = docker_name
                if record is not None:
                    record.docker_network_id = existing.id
                    record.docker_name = docker_name
                    record.last_synced_at = utcnow()
                continue

            spec = NetworkSpec(
                name=docker_name,
                driver=str(declaration.get("driver") or (record.driver if record else "bridge")),
                subnet=declaration.get("subnet") or (record.subnet if record else None),
                gateway=declaration.get("gateway") or (record.gateway if record else None),
                internal=internal,
                labels=self._labels(lab),
            )
            created = await self.docker.create_network(spec)
            mapping[local_name] = docker_name

            if record is None:
                record = Network(
                    name=docker_name,
                    description=f"Auto-created for lab '{lab.name}'",
                    driver=spec.driver,
                    internal=spec.internal,
                    subnet=created.subnet,
                    gateway=created.gateway,
                    lab_id=lab.id,
                    created_by_id=lab.owner_id,
                    labels=self._labels(lab),
                )
                self.session.add(record)
            record.docker_network_id = created.id
            record.docker_name = docker_name
            record.last_synced_at = utcnow()

        await self.session.flush()
        return mapping

    # ------------------------------------------------------------ container
    def _build_spec(
        self, lab: Lab, service: LabServiceModel, network_map: dict[str, str]
    ) -> ContainerSpec:
        networks = [network_map[name] for name in service.networks if name in network_map]
        if not networks and network_map:
            networks = [network_map.get("default") or next(iter(network_map.values()))]

        ports = [
            PortBinding(
                container_port=int(port["container"]),
                protocol=str(port.get("protocol", "tcp")),
                host_port=int(port["host"]) if port.get("host") else None,
            )
            for port in service.ports
            if port.get("container")
        ]

        mounts = [
            MountSpec(
                # Named volumes are namespaced per lab so two labs using the
                # same logical volume name never share data.
                source=(
                    f"cyberforge-{lab.slug}-{volume.get('source')}"
                    if volume.get("type", "volume") == "volume"
                    else str(volume.get("source"))
                ),
                target=str(volume.get("target")),
                type=str(volume.get("type", "volume")),
                read_only=volume.get("mode") == "ro",
            )
            for volume in service.volumes
            if volume.get("target")
        ]

        capabilities = service.capabilities or {}
        healthcheck: dict[str, Any] | None = None
        if service.healthcheck and service.healthcheck.get("test"):
            hc = service.healthcheck
            healthcheck = {
                "Test": hc["test"],
                "Interval": int(hc.get("interval_seconds", 30)) * 1_000_000_000,
                "Timeout": int(hc.get("timeout_seconds", 5)) * 1_000_000_000,
                "Retries": int(hc.get("retries", 3)),
                "StartPeriod": int(hc.get("start_period_seconds", 10)) * 1_000_000_000,
            }

        return ContainerSpec(
            name=self._container_name(lab, service),
            image=service.image,
            command=service.command,
            entrypoint=service.entrypoint,
            environment=dict(service.environment or {}),
            ports=ports,
            mounts=mounts,
            networks=networks,
            labels=self._labels(lab, service),
            working_dir=service.working_dir,
            user=service.user,
            cpu_limit=service.cpu_limit,
            memory_limit_mb=service.memory_limit_mb,
            restart_policy=service.restart_policy,
            cap_add=list(capabilities.get("add", [])),
            cap_drop=list(capabilities.get("drop", ["ALL"])),
            privileged=bool(capabilities.get("privileged", False)),
            healthcheck=healthcheck,
            hostname=service.name,
        )

    async def _ensure_image(self, reference: str) -> None:
        """Pull the image if it is not present locally.

        Done explicitly rather than relying on ``create``'s implicit pull so a
        slow or failing pull produces a clear, attributable error.
        """
        if await self.docker.image_exists(reference):
            return
        logger.info("pulling_image", reference=reference)
        await self.docker.pull_image(reference)

    async def _restore_volumes(self, lab: Lab, service: LabServiceModel, container_id: str) -> None:
        """Unpack any volume archives a snapshot restore staged for this service.

        Staged rather than written at restore time because a restore runs
        against a *stopped* lab: Docker can only write into a path through a
        container, and there is none until now.

        A failure here fails the service. Starting anyway would hand back a lab
        the user believes holds their restored data and does not — which is the
        silent-wrong-answer class this codebase refuses everywhere else.
        """
        pending = (lab.config or {}).get("pending_volume_restore") or []
        mine = [
            entry
            for entry in pending
            if isinstance(entry, dict)
            and entry.get("service") == service.name
            and entry.get("storage_key")
            and entry.get("target")
        ]
        if not mine:
            return

        # Imported here rather than at module scope: `StorageService` reaches
        # back into repositories that import this module's siblings, and the
        # lifecycle path only needs it on the rare restore branch.
        from app.services.storage.service import StorageService  # noqa: PLC0415

        storage = StorageService(self.session)
        for entry in mine:
            key = str(entry["storage_key"])
            stored = await storage.repo.get_by_key(key)
            if stored is None:
                raise DockerOperationError(
                    f"The volume archive for '{service.name}' is missing from storage "
                    f"({key}). The snapshot cannot be restored with its data."
                )
            data = await storage.read(stored)
            # Written to the mount's *parent*: a Docker archive read from
            # `/var/lib/x` contains an `x/` member, so unpacking at `/var/lib/x`
            # would produce `/var/lib/x/x`.
            target = str(entry["target"]).rstrip("/")
            parent = target.rsplit("/", 1)[0] or "/"
            await self.docker.put_archive(container_id, parent, data)
            logger.info(
                "volume_archive_restored",
                lab=lab.slug,
                service=service.name,
                target=target,
                bytes=len(data),
            )

    # ------------------------------------------------------------- actions
    async def start(
        self, lab: Lab, *, actor: User, request: RequestContext | None = None
    ) -> OperationResult:
        """Provision networks and containers, then start every service."""
        lab_state.next_status(lab.status_enum, LabAction.START)
        self._require_docker()
        await self._check_capacity(lab)

        if not lab.services:
            raise ConflictError(
                "This lab has no services defined. Add at least one service before starting it."
            )

        lab.status = LabStatus.PROVISIONING.value
        lab.status_message = "Provisioning networks and containers"
        await self.session.flush()

        result = OperationResult(
            lab_id=str(lab.id), action=LabAction.START.value, status=lab.status
        )

        try:
            network_map = await self._ensure_networks(lab)
        except Exception as exc:  # noqa: BLE001 — surface as a lab-level failure
            await self._mark_error(lab, f"Network provisioning failed: {exc}")
            record_lab_operation("start", success=False)
            result.status = lab.status
            result.message = str(exc)
            result.failed["networks"] = str(exc)
            return result

        for service in sorted(lab.services, key=lambda s: s.position):
            try:
                await self._ensure_image(service.image)

                # Reuse an existing container when one is already present, so a
                # retry after a partial failure is idempotent.
                existing = (
                    await self.docker.get_container(service.container_id)
                    if service.container_id
                    else None
                )
                if existing is None:
                    by_name = await self.docker.get_container(self._container_name(lab, service))
                    existing = by_name

                if existing is None:
                    info = await self.docker.create_container(
                        self._build_spec(lab, service, network_map)
                    )
                    service.container_id = info.id
                    service.container_name = info.name

                    # Only on the just-created branch, and only before the first
                    # start. Unpacking into a container that has been running
                    # would overwrite files under a live process.
                    await self._restore_volumes(lab, service, info.id)

                if existing is None or existing.state != "running":
                    await self.docker.start_container(service.container_id or existing.id)  # type: ignore[union-attr]

                service.state = ServiceState.RUNNING.value
                service.last_started_at = utcnow()
                service.last_exit_code = None
                result.succeeded.append(service.name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "lab_service_start_failed", lab=lab.slug, service=service.name, error=str(exc)
                )
                service.state = ServiceState.DEAD.value
                result.failed[service.name] = str(exc)

        await self.session.flush()

        if result.failed and not result.succeeded:
            await self._mark_error(lab, f"No services could be started: {_first_error(result)}")
            record_lab_operation("start", success=False)
        elif result.failed:
            lab.status = LabStatus.RUNNING.value
            lab.status_message = (
                f"{len(result.succeeded)} of {len(lab.services)} services started; "
                f"{len(result.failed)} failed"
            )
            lab.started_at = utcnow()
            lab.last_activity_at = utcnow()
            record_lab_operation("start", success=False)
        else:
            lab.status = LabStatus.RUNNING.value
            lab.status_message = None
            lab.started_at = utcnow()
            lab.last_activity_at = utcnow()
            record_lab_operation("start", success=True)
            # A staged restore is consumed by the first fully successful start.
            # Left in place it would overwrite the lab's data on every later
            # start, silently reverting work done since. Cleared only on full
            # success, so a partial failure can still be retried.
            if (lab.config or {}).get("pending_volume_restore"):
                lab.config = {**lab.config, "pending_volume_restore": []}

        await self.session.flush()
        result.status = lab.status
        result.message = lab.status_message or "Lab started"

        await self.events.emit(
            action=AuditAction.LAB_STARTED,
            verb="started",
            summary=f"{actor.display_name} started lab '{lab.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="play",
            severity="warning" if result.failed else "info",
            context=result.to_dict(),
            request=request,
            notify_user_id=lab.owner_id if result.failed else None,
            notification_title=f"Lab '{lab.name}' started with errors" if result.failed else None,
            notification_level=NotificationLevel.WARNING,
            notification_category=NotificationCategory.LAB,
            notification_url=f"/labs/{lab.id}",
        )
        self.monitor.invalidate()
        return result

    async def stop(
        self,
        lab: Lab,
        *,
        actor: User,
        force: bool = False,
        remove: bool = True,
        request: RequestContext | None = None,
    ) -> OperationResult:
        """Stop every container, optionally removing them.

        Containers are removed by default so a stopped lab holds no runtime
        resources — volumes are always preserved, which is what makes a restart
        resume from prior state.
        """
        lab_state.next_status(lab.status_enum, LabAction.STOP)

        lab.status = LabStatus.STOPPING.value
        await self.session.flush()
        result = OperationResult(lab_id=str(lab.id), action=LabAction.STOP.value, status=lab.status)

        for service in lab.services:
            if not service.container_id:
                service.state = ServiceState.PENDING.value
                continue
            try:
                await self.docker.stop_container(service.container_id, timeout=0 if force else 10)
                if remove:
                    await self.docker.remove_container(
                        service.container_id, force=force, volumes=False
                    )
                    service.container_id = None
                    service.container_name = None
                service.state = ServiceState.EXITED.value
                result.succeeded.append(service.name)
            except DockerUnavailableError:
                # The engine is gone, so the containers are too. Record the
                # intended state rather than blocking the user forever.
                service.container_id = None
                service.state = ServiceState.UNKNOWN.value
                result.succeeded.append(service.name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "lab_service_stop_failed", lab=lab.slug, service=service.name, error=str(exc)
                )
                result.failed[service.name] = str(exc)

        if lab.started_at:
            lab.total_runtime_seconds += int((utcnow() - lab.started_at).total_seconds())

        lab.status = LabStatus.STOPPED.value
        lab.status_message = (
            f"{len(result.failed)} service(s) could not be stopped cleanly"
            if result.failed
            else None
        )
        lab.stopped_at = utcnow()
        lab.slept_at = None
        lab.last_activity_at = utcnow()
        await self.session.flush()

        result.status = lab.status
        result.message = lab.status_message or "Lab stopped"
        record_lab_operation("stop", success=not result.failed)

        await self.events.emit(
            action=AuditAction.LAB_STOPPED,
            verb="stopped",
            summary=f"{actor.display_name} stopped lab '{lab.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="square",
            context=result.to_dict(),
            request=request,
        )
        self.monitor.invalidate()
        return result

    async def sleep(
        self, lab: Lab, *, actor: User, request: RequestContext | None = None
    ) -> OperationResult:
        """Pause every container — frees CPU, retains memory (ADR-0011)."""
        lab_state.next_status(lab.status_enum, LabAction.SLEEP)
        self._require_docker()

        result = OperationResult(
            lab_id=str(lab.id), action=LabAction.SLEEP.value, status=lab.status
        )
        for service in lab.services:
            if not service.container_id:
                continue
            try:
                await self.docker.pause_container(service.container_id)
                service.state = ServiceState.PAUSED.value
                result.succeeded.append(service.name)
            except Exception as exc:  # noqa: BLE001
                result.failed[service.name] = str(exc)

        if result.failed and not result.succeeded:
            record_lab_operation("sleep", success=False)
            result.message = f"Could not pause any service: {_first_error(result)}"
            result.status = lab.status
            return result

        lab.status = LabStatus.SLEEPING.value
        lab.status_message = None
        lab.slept_at = utcnow()
        lab.last_activity_at = utcnow()
        await self.session.flush()

        result.status = lab.status
        result.message = "Lab is sleeping — CPU released, memory retained"
        record_lab_operation("sleep", success=True)

        await self.events.emit(
            action=AuditAction.LAB_SLEPT,
            verb="put to sleep",
            summary=f"{actor.display_name} put lab '{lab.name}' to sleep",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="moon",
            context=result.to_dict(),
            request=request,
        )
        self.monitor.invalidate()
        return result

    async def resume(
        self, lab: Lab, *, actor: User, request: RequestContext | None = None
    ) -> OperationResult:
        """Unpause every container."""
        lab_state.next_status(lab.status_enum, LabAction.RESUME)
        self._require_docker()

        result = OperationResult(
            lab_id=str(lab.id), action=LabAction.RESUME.value, status=lab.status
        )
        for service in lab.services:
            if not service.container_id:
                continue
            try:
                await self.docker.unpause_container(service.container_id)
                service.state = ServiceState.RUNNING.value
                result.succeeded.append(service.name)
            except Exception as exc:  # noqa: BLE001
                result.failed[service.name] = str(exc)

        lab.status = LabStatus.RUNNING.value
        lab.status_message = (
            f"{len(result.failed)} service(s) failed to resume" if result.failed else None
        )
        lab.slept_at = None
        lab.last_activity_at = utcnow()
        await self.session.flush()

        result.status = lab.status
        result.message = lab.status_message or "Lab resumed"
        record_lab_operation("resume", success=not result.failed)

        await self.events.emit(
            action=AuditAction.LAB_RESUMED,
            verb="resumed",
            summary=f"{actor.display_name} resumed lab '{lab.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="play",
            context=result.to_dict(),
            request=request,
        )
        self.monitor.invalidate()
        return result

    async def restart(
        self, lab: Lab, *, actor: User, request: RequestContext | None = None
    ) -> OperationResult:
        """Stop then start. Implemented as a composition so both halves keep
        their own validation, auditing and partial-failure handling."""
        lab_state.next_status(lab.status_enum, LabAction.RESTART)
        await self.stop(lab, actor=actor, remove=True, request=request)
        # `stop` leaves the lab STOPPED, which is a legal source for START.
        return await self.start(lab, actor=actor, request=request)

    async def archive(
        self, lab: Lab, *, actor: User, request: RequestContext | None = None
    ) -> OperationResult:
        """Release runtime resources and mark the lab read-only."""
        lab_state.next_status(lab.status_enum, LabAction.ARCHIVE)

        result = OperationResult(
            lab_id=str(lab.id), action=LabAction.ARCHIVE.value, status=lab.status
        )
        if lab_state.holds_resources(lab.status_enum):
            await self.stop(lab, actor=actor, remove=True, request=request)

        # Remove lab-scoped networks; shared networks are left alone.
        for network in await self.networks.list_for_lab(lab.id):
            if network.docker_network_id:
                try:
                    await self.docker.remove_network(network.docker_network_id)
                except Exception as exc:  # noqa: BLE001 — best effort
                    logger.warning("network_remove_failed", network=network.name, error=str(exc))
                network.docker_network_id = None

        lab.status = LabStatus.ARCHIVED.value
        lab.status_message = None
        lab.archived_at = utcnow()
        await self.session.flush()

        result.status = lab.status
        result.message = "Lab archived"
        record_lab_operation("archive", success=True)

        await self.events.emit(
            action=AuditAction.LAB_ARCHIVED,
            verb="archived",
            summary=f"{actor.display_name} archived lab '{lab.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="archive",
            request=request,
        )
        self.monitor.invalidate()
        return result

    async def unarchive(
        self, lab: Lab, *, actor: User, request: RequestContext | None = None
    ) -> OperationResult:
        lab_state.next_status(lab.status_enum, LabAction.UNARCHIVE)
        lab.status = LabStatus.STOPPED.value
        lab.archived_at = None
        lab.last_activity_at = utcnow()
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.LAB_UPDATED,
            verb="unarchived",
            summary=f"{actor.display_name} unarchived lab '{lab.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="archive-restore",
            request=request,
        )
        return OperationResult(
            lab_id=str(lab.id),
            action=LabAction.UNARCHIVE.value,
            status=lab.status,
            message="Lab unarchived",
        )

    # ---------------------------------------------------------- reconcile --
    async def reconcile(self, lab: Lab) -> Lab:
        """Refresh the lab's observed state from the Docker engine.

        Necessary because containers can die, be stopped externally, or vanish
        entirely between requests. Without this, the UI would show a "running"
        lab whose containers no longer exist.
        """
        if not self.docker.available:
            return lab

        observed: list[ServiceState] = []
        for service in lab.services:
            if not service.container_id:
                service.state = ServiceState.PENDING.value
                observed.append(ServiceState.PENDING)
                continue

            info = await self.docker.get_container(service.container_id)
            if info is None:
                service.container_id = None
                service.container_name = None
                service.state = ServiceState.PENDING.value
                observed.append(ServiceState.PENDING)
                continue

            state = _STATE_MAP.get(info.state, ServiceState.UNKNOWN)
            service.state = state.value
            service.health = info.health
            service.last_exit_code = info.exit_code
            observed.append(state)

        derived = self._derive_lab_status(lab, observed)
        if derived is not None and derived.value != lab.status:
            logger.info(
                "lab_status_reconciled", lab=lab.slug, previous=lab.status, current=derived.value
            )
            lab.status = derived.value

        await self.session.flush()
        return lab

    @staticmethod
    def _derive_lab_status(lab: Lab, states: list[ServiceState]) -> LabStatus | None:
        """Infer lab status from its containers' observed states.

        Only applied to labs that claim to hold resources — a DRAFT or ARCHIVED
        lab is defined by its record, not by Docker.
        """
        if lab.status_enum not in {LabStatus.RUNNING, LabStatus.SLEEPING, LabStatus.PROVISIONING}:
            return None
        if not states:
            return LabStatus.STOPPED
        if all(state is ServiceState.PAUSED for state in states):
            return LabStatus.SLEEPING
        if any(state is ServiceState.RUNNING for state in states):
            return LabStatus.RUNNING
        if all(
            state in {ServiceState.PENDING, ServiceState.EXITED, ServiceState.DEAD}
            for state in states
        ):
            return LabStatus.STOPPED
        return None

    # ------------------------------------------------------------- helpers
    async def _mark_error(self, lab: Lab, message: str) -> None:
        lab.status = LabStatus.ERROR.value
        lab.status_message = message[:500]
        await self.session.flush()

    async def dispatch(
        self,
        lab: Lab,
        action: LabAction,
        *,
        actor: User,
        force: bool = False,
        request: RequestContext | None = None,
    ) -> OperationResult:
        """Route a lifecycle verb to its handler."""
        handlers = {
            LabAction.START: lambda: self.start(lab, actor=actor, request=request),
            LabAction.STOP: lambda: self.stop(lab, actor=actor, force=force, request=request),
            LabAction.SLEEP: lambda: self.sleep(lab, actor=actor, request=request),
            LabAction.RESUME: lambda: self.resume(lab, actor=actor, request=request),
            LabAction.RESTART: lambda: self.restart(lab, actor=actor, request=request),
            LabAction.ARCHIVE: lambda: self.archive(lab, actor=actor, request=request),
            LabAction.UNARCHIVE: lambda: self.unarchive(lab, actor=actor, request=request),
        }
        handler = handlers.get(action)
        if handler is None:
            raise ConflictError(f"'{action.value}' is not a lifecycle action")
        return await handler()


def _first_error(result: OperationResult) -> str:
    return next(iter(result.failed.values()), "unknown error")
