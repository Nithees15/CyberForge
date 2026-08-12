# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Container, image and volume operations.

Reads pass straight through to the Docker adapter and are enriched with
CyberForge ownership information (which lab a container belongs to), so the
containers page can distinguish managed containers from everything else running
on the host.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.enums import AuditAction, ServiceState
from app.models.user import User
from app.repositories.lab import LabRepository, LabServiceRepository
from app.schemas.container import ContainerExecRequest
from app.services.audit_service import EventRecorder, RequestContext
from app.services.docker import ContainerInfo, DockerAdapter, get_docker

logger = get_logger(__name__)


class ContainerService:
    """Docker container/image/volume operations with CyberForge context."""

    def __init__(
        self,
        session: AsyncSession,
        docker: DockerAdapter | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.docker = docker or get_docker()
        self.labs = LabRepository(session)
        self.services = LabServiceRepository(session)
        self.events = EventRecorder(session)

    @property
    def namespace(self) -> str:
        return self.settings.docker_label_namespace

    # ------------------------------------------------------------ enrichment
    async def _lab_context(self, info: ContainerInfo) -> dict[str, Any]:
        """Resolve which lab (if any) owns a container.

        Uses the CyberForge label first because it survives a container being
        recreated; falls back to the recorded container id.
        """
        lab_id = info.labels.get(f"{self.namespace}.lab.id")
        service_name = info.labels.get(f"{self.namespace}.service.name")
        managed = info.labels.get(f"{self.namespace}.managed") == "true"

        lab_name: str | None = None
        if lab_id:
            try:
                lab = await self.labs.get(uuid.UUID(lab_id))
                lab_name = lab.name if lab else None
            except (ValueError, TypeError):
                lab_id = None

        if not lab_id:
            service = await self.services.get_by_container_id(info.id)
            if service is not None:
                lab_id = str(service.lab_id)
                service_name = service.name
                managed = True
                lab = await self.labs.get(service.lab_id)
                lab_name = lab.name if lab else None

        return {
            "lab_id": lab_id,
            "lab_name": lab_name,
            "service_name": service_name,
            "managed": managed,
        }

    def _to_summary(self, info: ContainerInfo, context: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": info.id,
            "short_id": info.short_id,
            "name": info.name,
            "image": info.image,
            "image_id": info.image_id,
            "state": info.state,
            "status": info.status,
            "health": info.health,
            "created_at": info.created_at,
            "started_at": info.started_at,
            "labels": info.labels,
            "networks": info.networks,
            "ports": [
                {
                    "container_port": p.container_port,
                    "host_port": p.host_port,
                    "protocol": p.protocol,
                    "host_ip": p.host_ip,
                }
                for p in info.ports
            ],
            **context,
        }

    # ------------------------------------------------------------------ read
    async def list_containers(
        self,
        *,
        all_containers: bool = True,
        managed_only: bool = False,
        lab_id: uuid.UUID | None = None,
    ) -> list[dict[str, Any]]:
        labels = {f"{self.namespace}.managed": "true"} if managed_only else None
        if lab_id is not None:
            labels = {f"{self.namespace}.lab.id": str(lab_id)}

        containers = await self.docker.list_containers(all_containers=all_containers, labels=labels)
        return [self._to_summary(info, await self._lab_context(info)) for info in containers]

    async def get_container(self, container_id: str) -> dict[str, Any]:
        info = await self.docker.get_container(container_id)
        if info is None:
            raise NotFoundError("Container", container_id)

        context = await self._lab_context(info)
        detail = self._to_summary(info, context)
        detail.update(
            {
                "command": info.command,
                "entrypoint": info.entrypoint,
                "working_dir": info.working_dir,
                "user": info.user,
                "environment": _redact_environment(info.environment),
                "mounts": [
                    {
                        "source": m.source,
                        "destination": m.target,
                        "mode": "ro" if m.read_only else "rw",
                        "type": m.type,
                        "rw": not m.read_only,
                    }
                    for m in info.mounts
                ],
                "restart_policy": info.restart_policy,
                "restart_count": info.restart_count,
                "exit_code": info.exit_code,
                "platform": info.platform,
                "resource_limits": info.resource_limits,
                "network_settings": info.network_settings,
            }
        )
        return detail

    async def logs(
        self,
        container_id: str,
        *,
        tail: int = 200,
        since: datetime | None = None,
        timestamps: bool = False,
    ) -> dict[str, Any]:
        lines = await self.docker.container_logs(
            container_id, tail=tail, since=since, timestamps=timestamps
        )
        return {
            "container_id": container_id,
            "lines": lines,
            "truncated": len(lines) >= tail,
            "tail": tail,
            "since": since,
        }

    async def stats(self, container_id: str) -> dict[str, Any]:
        info = await self.docker.container_stats(container_id)
        if info is None:
            raise NotFoundError("Container stats", container_id)
        return {
            "container_id": info.container_id,
            "name": info.name,
            "cpu_percent": info.cpu_percent,
            "memory_usage_bytes": info.memory_usage_bytes,
            "memory_limit_bytes": info.memory_limit_bytes,
            "memory_percent": info.memory_percent,
            "network_rx_bytes": info.network_rx_bytes,
            "network_tx_bytes": info.network_tx_bytes,
            "block_read_bytes": info.block_read_bytes,
            "block_write_bytes": info.block_write_bytes,
            "pids": info.pids,
            "sampled_at": utcnow(),
        }

    # --------------------------------------------------------------- control
    async def _sync_service_state(self, container_id: str, state: ServiceState) -> None:
        """Keep the lab's recorded state consistent with a direct container action."""
        service = await self.services.get_by_container_id(container_id)
        if service is not None:
            service.state = state.value
            if state is ServiceState.RUNNING:
                service.last_started_at = utcnow()
            await self.session.flush()

    async def start(
        self, container_id: str, *, actor: User, request: RequestContext | None = None
    ) -> dict[str, Any]:
        await self.docker.start_container(container_id)
        await self._sync_service_state(container_id, ServiceState.RUNNING)
        await self._audit(AuditAction.CONTAINER_STARTED, container_id, actor, "started", request)
        return await self.get_container(container_id)

    async def stop(
        self,
        container_id: str,
        *,
        actor: User,
        timeout: int = 10,
        request: RequestContext | None = None,
    ) -> dict[str, Any]:
        await self.docker.stop_container(container_id, timeout=timeout)
        await self._sync_service_state(container_id, ServiceState.EXITED)
        await self._audit(AuditAction.CONTAINER_STOPPED, container_id, actor, "stopped", request)
        return await self.get_container(container_id)

    async def restart(
        self,
        container_id: str,
        *,
        actor: User,
        timeout: int = 10,
        request: RequestContext | None = None,
    ) -> dict[str, Any]:
        await self.docker.restart_container(container_id, timeout=timeout)
        await self._sync_service_state(container_id, ServiceState.RUNNING)
        await self._audit(
            AuditAction.CONTAINER_RESTARTED, container_id, actor, "restarted", request
        )
        return await self.get_container(container_id)

    async def remove(
        self,
        container_id: str,
        *,
        actor: User,
        force: bool = False,
        volumes: bool = False,
        request: RequestContext | None = None,
    ) -> None:
        """Remove a container, detaching it from its lab service record."""
        service = await self.services.get_by_container_id(container_id)
        await self.docker.remove_container(container_id, force=force, volumes=volumes)
        if service is not None:
            service.container_id = None
            service.container_name = None
            service.state = ServiceState.PENDING.value
            await self.session.flush()
        await self._audit(AuditAction.CONTAINER_REMOVED, container_id, actor, "removed", request)

    async def exec_command(
        self,
        container_id: str,
        payload: ContainerExecRequest,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> dict[str, Any]:
        """Run a single non-interactive command (ADR-0023).

        Disabled by default. This is remote code execution inside a container,
        so it is gated by configuration *and* permission, and always audited
        with the full command line.
        """
        if not self.settings.docker_exec_enabled:
            raise ConflictError(
                "Container command execution is disabled. Set CYBERFORGE_DOCKER_EXEC_ENABLED=true "
                "to enable it; note that this grants code execution inside lab containers.",
                code="exec_disabled",
            )
        if not actor.is_superuser and actor.role != "administrator":
            raise PermissionDeniedError("Container command execution requires administrator rights")

        result = await self.docker.exec_command(
            container_id,
            payload.command,
            workdir=payload.working_dir,
            user=payload.user,
            environment=payload.environment,
            timeout=payload.timeout_seconds,
        )

        await self.events.audit.record(
            AuditAction.CONTAINER_EXEC,
            actor=actor,
            resource_type="container",
            resource_id=container_id,
            message=f"Executed: {' '.join(payload.command)[:400]}",
            context={"exit_code": result.exit_code, "command": payload.command},
            request=request,
        )

        return {
            "container_id": container_id,
            "exit_code": result.exit_code,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "duration_ms": result.duration_ms,
            "truncated": result.truncated,
        }

    async def _audit(
        self,
        action: AuditAction,
        container_id: str,
        actor: User,
        verb: str,
        request: RequestContext | None,
    ) -> None:
        await self.events.emit(
            action=action,
            verb=f"{verb} a container",
            summary=f"{actor.display_name} {verb} container {container_id[:12]}",
            actor=actor,
            resource_type="container",
            resource_id=container_id,
            resource_label=container_id[:12],
            icon="box",
            request=request,
        )

    # ------------------------------------------------------ images & volumes
    async def list_images(self) -> list[dict[str, Any]]:
        images = await self.docker.list_images()
        containers = await self.docker.list_containers(all_containers=True)
        in_use = {c.image_id for c in containers if c.image_id} | {c.image for c in containers}

        return [
            {
                "id": image.id,
                "short_id": image.short_id,
                "tags": image.tags,
                "size_bytes": image.size_bytes,
                "created_at": image.created_at,
                "architecture": image.architecture,
                "os": image.os,
                "in_use": image.id in in_use or any(tag in in_use for tag in image.tags),
                "labels": image.labels,
            }
            for image in images
        ]

    async def pull_image(
        self, reference: str, *, actor: User, request: RequestContext | None = None
    ) -> dict[str, Any]:
        image = await self.docker.pull_image(reference)
        await self.events.activity.record(
            "pulled an image",
            f"{actor.display_name} pulled image '{reference}'",
            actor=actor,
            object_type="image",
            object_id=image.short_id,
            object_label=reference,
            icon="download",
        )
        return {
            "id": image.id,
            "short_id": image.short_id,
            "tags": image.tags,
            "size_bytes": image.size_bytes,
            "created_at": image.created_at,
            "architecture": image.architecture,
            "os": image.os,
            "in_use": False,
            "labels": image.labels,
        }

    async def remove_image(self, image_id: str, *, force: bool = False) -> None:
        await self.docker.remove_image(image_id, force=force)

    async def list_volumes(self, *, managed_only: bool = False) -> list[dict[str, Any]]:
        labels = {f"{self.namespace}.managed": "true"} if managed_only else None
        volumes = await self.docker.list_volumes(labels=labels)
        containers = await self.docker.list_containers(all_containers=True)
        in_use = {mount.source for c in containers for mount in c.mounts}

        return [
            {
                "name": volume.name,
                "driver": volume.driver,
                "mountpoint": volume.mountpoint,
                "created_at": volume.created_at,
                "labels": volume.labels,
                "scope": volume.scope,
                "size_bytes": volume.size_bytes,
                "in_use": volume.name in in_use,
                "managed": volume.name.startswith("cyberforge-")
                or volume.labels.get(f"{self.namespace}.managed") == "true",
            }
            for volume in volumes
        ]

    async def remove_volume(self, name: str, *, force: bool = False) -> None:
        await self.docker.remove_volume(name, force=force)

    async def prune(
        self, resource: str, *, actor: User, request: RequestContext | None = None
    ) -> dict[str, Any]:
        deleted, reclaimed = await self.docker.prune(resource)
        await self.events.audit.record(
            f"docker.prune.{resource}",
            actor=actor,
            resource_type="docker",
            resource_id=resource,
            message=f"Pruned {len(deleted)} unused {resource}, reclaiming {reclaimed} bytes",
            context={"deleted": deleted[:50], "space_reclaimed_bytes": reclaimed},
            request=request,
        )
        return {"resource": resource, "deleted": deleted, "space_reclaimed_bytes": reclaimed}

    async def engine_info(self) -> dict[str, Any]:
        info = await self.docker.info()
        volumes = len(await self.docker.list_volumes()) if info.available else 0
        networks = len(await self.docker.list_networks()) if info.available else 0
        return {
            "available": info.available,
            "version": info.version,
            "api_version": info.api_version,
            "os": info.os,
            "architecture": info.architecture,
            "kernel_version": info.kernel_version,
            "total_memory_bytes": info.total_memory_bytes,
            "cpus": info.cpus,
            "containers_total": info.containers_total,
            "containers_running": info.containers_running,
            "containers_paused": info.containers_paused,
            "containers_stopped": info.containers_stopped,
            "images_total": info.images_total,
            "volumes_total": volumes,
            "networks_total": networks,
            "server_error": info.error,
            "checked_at": utcnow(),
        }


#: Environment variable names whose values are masked in API responses.
_SENSITIVE_ENV_HINTS = ("password", "secret", "token", "key", "credential", "passwd", "auth")


def _redact_environment(environment: dict[str, str]) -> dict[str, str]:
    """Mask credential-looking environment values.

    Container environment is visible to anyone with ``container:read``, and lab
    definitions routinely carry seeded credentials. Masking by key name is
    imperfect but strictly better than echoing secrets into the UI and logs.
    """
    redacted: dict[str, str] = {}
    for key, value in environment.items():
        lowered = key.lower()
        if any(hint in lowered for hint in _SENSITIVE_ENV_HINTS) and value:
            redacted[key] = "***redacted***"
        else:
            redacted[key] = value
    return redacted
