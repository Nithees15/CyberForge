# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Lab snapshots.

A CyberForge snapshot captures the lab **definition** plus the runtime metadata
needed to reproduce it: image references (resolved to digests where possible),
service specs, network layout and the lab's status at capture time.

Volume contents are captured **only when asked for**, and only when the operator
has enabled it server-side. That double gate is deliberate: a lab volume can
hold whatever an exercise gathered, and copying it into object storage is a
data-handling decision rather than a convenience default. When it is off — which
is the default — a snapshot is the definition and nothing more.

Container *filesystem layers* are never captured, in either mode. Data written
outside a declared volume is not part of any snapshot. The manifest records
``captures_volume_data`` and ``captures_container_filesystem`` explicitly, so a
restore can never silently claim more fidelity than it delivers.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import ConflictError, NotFoundError
from app.core.logging import get_logger
from app.db.base import utcnow
from app.models.enums import (
    AuditAction,
    LabStatus,
    SnapshotKind,
    SnapshotStatus,
    StorageKind,
)
from app.models.lab import Lab, Snapshot
from app.models.lab import LabService as LabServiceModel
from app.models.user import User
from app.repositories.lab import LabRepository, LabServiceRepository, SnapshotRepository
from app.schemas.lab import SnapshotCreate, SnapshotRestoreRequest
from app.services.audit_service import EventRecorder, RequestContext
from app.services.docker import DockerAdapter, get_docker
from app.services.storage.service import StorageService

logger = get_logger(__name__)

SNAPSHOT_FORMAT_VERSION = "1.0"


class SnapshotService:
    """Creates, restores and deletes lab snapshots."""

    def __init__(
        self,
        session: AsyncSession,
        docker: DockerAdapter | None = None,
        storage: StorageService | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.docker = docker or get_docker()
        self.storage = storage or StorageService(session)
        self.repo = SnapshotRepository(session)
        self.labs = LabRepository(session)
        self.services = LabServiceRepository(session)
        self.events = EventRecorder(session)

    # ------------------------------------------------------------------ read
    async def get(self, snapshot_id: uuid.UUID) -> Snapshot:
        snapshot = await self.repo.get(snapshot_id)
        if snapshot is None:
            raise NotFoundError("Snapshot", snapshot_id)
        return snapshot

    async def list_for_lab(self, lab_id: uuid.UUID) -> list[Snapshot]:
        return await self.repo.list_for_lab(lab_id)

    async def total_size(self, *, lab_id: uuid.UUID | None = None) -> int:
        return await self.repo.total_size(lab_id=lab_id)

    # ---------------------------------------------------------------- create
    async def create(
        self,
        lab: Lab,
        payload: SnapshotCreate,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Snapshot:
        """Capture a snapshot of ``lab``."""
        if await self.repo.name_exists(lab.id, payload.name):
            raise ConflictError(
                f"A snapshot named '{payload.name}' already exists for this lab",
                code="already_exists",
            )

        snapshot = Snapshot(
            lab_id=lab.id,
            name=payload.name,
            description=payload.description,
            kind=payload.kind.value,
            status=SnapshotStatus.CREATING.value,
            lab_status_at_capture=lab.status,
            created_by_id=actor.id,
        )
        self.session.add(snapshot)
        await self.session.flush()

        try:
            manifest = await self._build_manifest(lab)
            if payload.include_volume_data:
                archives, captured_bytes = await self._capture_volumes(
                    lab, actor=actor, request=request
                )
                manifest["captures_volume_data"] = True
                manifest["volume_archives"] = archives
                manifest["volume_bytes"] = captured_bytes

            payload_bytes = json.dumps(manifest, indent=2, default=str, sort_keys=True).encode(
                "utf-8"
            )

            stored = await self.storage.store_bytes(
                payload_bytes,
                filename=f"{lab.slug}-{payload.name}.snapshot.json",
                kind=StorageKind.SNAPSHOT,
                content_type="application/json",
                owner=actor,
                lab_id=lab.id,
                request=request,
                audit=False,  # the snapshot event below is the meaningful record
            )

            snapshot.manifest = manifest
            snapshot.storage_key = stored.object_key
            snapshot.size_bytes = stored.size_bytes
            snapshot.checksum = hashlib.sha256(payload_bytes).hexdigest()
            snapshot.status = SnapshotStatus.READY.value
            snapshot.status_message = None
        except Exception as exc:
            logger.exception("snapshot_create_failed", lab=lab.slug, snapshot=payload.name)
            snapshot.status = SnapshotStatus.FAILED.value
            snapshot.status_message = str(exc)[:500]
            await self.session.flush()
            raise

        await self.session.flush()

        await self.events.emit(
            action=AuditAction.LAB_SNAPSHOT_CREATED,
            verb="snapshotted",
            summary=f"{actor.display_name} snapshotted lab '{lab.name}' as '{snapshot.name}'",
            actor=actor,
            resource_type="snapshot",
            resource_id=snapshot.id,
            resource_label=snapshot.name,
            icon="camera",
            context={"lab_id": str(lab.id), "size_bytes": snapshot.size_bytes},
            request=request,
        )
        return snapshot

    async def _build_manifest(self, lab: Lab) -> dict[str, Any]:
        """Assemble the reproducible description of the lab.

        Image references are resolved to their local image id where the engine
        is reachable, so a restore can detect that the tag has since moved.
        """
        services = await self.services.list_for_lab(lab.id)

        image_digests: dict[str, str | None] = {}
        if self.docker.available:
            for service in services:
                if service.image in image_digests:
                    continue
                info = (
                    await self.docker.get_container(service.container_id)
                    if service.container_id
                    else None
                )
                image_digests[service.image] = info.image_id if info else None

        return {
            "format_version": SNAPSHOT_FORMAT_VERSION,
            "captured_at": utcnow(),
            # Explicit about what this snapshot does and does not contain.
            "captures_definition": True,
            "captures_volume_data": False,
            "captures_container_filesystem": False,
            "lab": {
                "id": str(lab.id),
                "slug": lab.slug,
                "name": lab.name,
                "description": lab.description,
                "objective": lab.objective,
                "status": lab.status,
                "category": lab.category,
                "difficulty": lab.difficulty,
                "visibility": lab.visibility,
                "cpu_limit": lab.cpu_limit,
                "memory_limit_mb": lab.memory_limit_mb,
                "disk_limit_mb": lab.disk_limit_mb,
                "auto_sleep_minutes": lab.auto_sleep_minutes,
                "config": lab.config,
                "revision": lab.revision,
            },
            "services": [_service_manifest(service) for service in services],
            "image_digests": image_digests,
            "tags": [tag.name for tag in lab.tags],
        }

    # -------------------------------------------------------- volume capture
    async def _capture_volumes(
        self,
        lab: Lab,
        *,
        actor: User,
        request: RequestContext | None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Read each declared volume out of its running container.

        Docker can only read a path through a container, so this needs the lab
        running — the volume is reachable only where it is mounted. A stopped
        lab is refused rather than quietly producing a definition-only snapshot
        the caller believes contains their data.
        """
        if not self.settings.snapshot_volume_capture_enabled:
            raise ConflictError(
                "Volume capture is disabled on this server. Set "
                "CYBERFORGE_SNAPSHOT_VOLUME_CAPTURE_ENABLED=1 to allow it.",
                code="volume_capture_disabled",
            )
        if not self.docker.available:
            raise ConflictError(
                "Volume capture needs the Docker engine, which is not reachable.",
                code="docker_unavailable",
            )
        if lab.status_enum is not LabStatus.RUNNING:
            raise ConflictError(
                f"Lab '{lab.name}' is {lab.status}. Volume contents can only be read while the "
                "lab is running, because the volume is reachable only through its container.",
                code="invalid_state_transition",
            )

        services = await self.services.list_for_lab(lab.id)
        archives: list[dict[str, Any]] = []
        total = 0

        for service in services:
            if not service.container_id:
                continue
            for mount in service.volumes or []:
                target = str(mount.get("target") or "")
                # Bind and tmpfs mounts are deliberately skipped. A bind lives on
                # the host and is not the lab's to copy; a tmpfs is by definition
                # not meant to survive.
                if not target or mount.get("type", "volume") != "volume":
                    continue

                remaining = self.settings.snapshot_max_total_volume_bytes - total
                if remaining <= 0:
                    raise ConflictError(
                        "This lab's volumes exceed the "
                        f"{self.settings.snapshot_max_total_volume_bytes // (1024 * 1024)} MiB "
                        "total capture limit.",
                        code="payload_too_large",
                    )

                data = await self.docker.get_archive(
                    service.container_id,
                    target,
                    max_bytes=min(self.settings.snapshot_max_volume_bytes, remaining),
                )
                total += len(data)

                stored = await self.storage.store_bytes(
                    data,
                    filename=f"{lab.slug}-{service.name}{target.replace('/', '-')}.tar",
                    kind=StorageKind.SNAPSHOT,
                    content_type="application/x-tar",
                    owner=actor,
                    lab_id=lab.id,
                    request=request,
                    audit=False,  # the snapshot event is the meaningful record
                )
                archives.append(
                    {
                        "service": service.name,
                        "target": target,
                        "source": mount.get("source"),
                        "storage_key": stored.object_key,
                        "size_bytes": stored.size_bytes,
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }
                )

        logger.info("snapshot_volumes_captured", lab=lab.slug, archives=len(archives), bytes=total)
        return archives, total

    # --------------------------------------------------------------- restore
    async def restore(
        self,
        snapshot: Snapshot,
        payload: SnapshotRestoreRequest,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Lab:
        """Restore a lab's definition from a snapshot.

        The lab must not be holding runtime resources — restoring under a
        running lab would leave orphaned containers whose definition no longer
        matches the record.
        """
        if snapshot.status != SnapshotStatus.READY.value:
            raise ConflictError(
                f"Snapshot '{snapshot.name}' is in state '{snapshot.status}' and cannot be restored"
            )

        lab = await self.labs.get_full(snapshot.lab_id)
        if lab is None:
            raise NotFoundError("Lab", snapshot.lab_id)

        if lab.status_enum in {LabStatus.RUNNING, LabStatus.SLEEPING, LabStatus.PROVISIONING}:
            raise ConflictError(
                f"Stop lab '{lab.name}' before restoring a snapshot. "
                "Restoring while containers are running would leave them orphaned.",
                code="invalid_state_transition",
            )

        # Safety snapshot first: a restore is destructive to the current
        # definition, and being able to undo it is worth one extra row.
        if payload.create_safety_snapshot:
            await self.create(
                lab,
                SnapshotCreate(
                    name=f"pre-restore-{utcnow():%Y%m%d-%H%M%S}",
                    description=f"Automatic safety snapshot taken before restoring '{snapshot.name}'",
                    kind=SnapshotKind.PRE_RESTORE,
                ),
                actor=actor,
                request=request,
            )

        snapshot.status = SnapshotStatus.RESTORING.value
        await self.session.flush()

        try:
            manifest = snapshot.manifest or {}
            lab_data: dict[str, Any] = manifest.get("lab", {})
            for field in (
                "name",
                "description",
                "objective",
                "category",
                "difficulty",
                "cpu_limit",
                "memory_limit_mb",
                "disk_limit_mb",
                "auto_sleep_minutes",
                "config",
            ):
                if field in lab_data:
                    setattr(lab, field, lab_data[field])

            # Replace services wholesale — a field-by-field merge would leave
            # services that were added after the snapshot was taken.
            await self.services.delete_for_lab(lab.id)
            for entry in manifest.get("services", []):
                self.session.add(_service_from_manifest(lab.id, entry))

            # Volume data cannot be written now: a restore runs against a
            # stopped lab, and there is no container to unpack an archive into.
            # It is staged on the lab instead, and the next start unpacks it
            # between create and start. `config` was just overwritten from the
            # manifest above, so this has to come after that assignment.
            lab.config = {
                **(lab.config or {}),
                **_pending_restore(manifest, requested=payload.restore_volume_data),
            }

            lab.revision += 1
            lab.status = LabStatus.STOPPED.value
            lab.status_message = f"Restored from snapshot '{snapshot.name}'"
            lab.last_activity_at = utcnow()

            snapshot.status = SnapshotStatus.READY.value
            snapshot.restored_at = utcnow()
            snapshot.restore_count += 1
            await self.session.flush()
        except Exception as exc:
            snapshot.status = SnapshotStatus.FAILED.value
            snapshot.status_message = f"Restore failed: {exc}"[:500]
            await self.session.flush()
            raise

        await self.events.emit(
            action=AuditAction.LAB_SNAPSHOT_RESTORED,
            verb="restored",
            summary=f"{actor.display_name} restored lab '{lab.name}' from snapshot '{snapshot.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="rotate-ccw",
            severity="warning",
            context={"snapshot_id": str(snapshot.id), "snapshot_name": snapshot.name},
            request=request,
        )
        return await self.labs.get_full(lab.id) or lab

    # ---------------------------------------------------------------- delete
    async def delete(
        self,
        snapshot: Snapshot,
        *,
        actor: User,
        hard: bool = False,
        request: RequestContext | None = None,
    ) -> None:
        name = snapshot.name
        if hard:
            # The manifest *and* every volume archive it points at. Deleting only
            # the manifest would leave the archives as unreferenced objects that
            # nothing can ever find again — and volume archives are the largest
            # thing this service writes.
            keys = [snapshot.storage_key] if snapshot.storage_key else []
            keys += [
                str(entry["storage_key"])
                for entry in (snapshot.manifest or {}).get("volume_archives", [])
                if isinstance(entry, dict) and entry.get("storage_key")
            ]
            for key in keys:
                stored = await self.storage.repo.get_by_key(key)
                if stored is not None:
                    await self.storage.delete(stored, actor=actor, hard=True, request=request)

        await self.repo.delete(snapshot, hard=hard)
        await self.events.emit(
            action=AuditAction.LAB_SNAPSHOT_DELETED,
            verb="deleted a snapshot of",
            summary=f"{actor.display_name} deleted snapshot '{name}'",
            actor=actor,
            resource_type="snapshot",
            resource_id=snapshot.id,
            resource_label=name,
            icon="trash",
            severity="warning",
            request=request,
        )


#: Where a pending volume restore is parked between `restore` and the next
#: `start`. Public by design — it shows up in the lab detail response, so an
#: operator can see that a start is going to write data before it happens.
PENDING_VOLUME_RESTORE_KEY = "pending_volume_restore"


def _pending_restore(manifest: dict[str, Any], *, requested: bool) -> dict[str, Any]:
    """The `config` fragment that stages (or clears) a volume restore.

    Always returns the key, so a restore from a definition-only snapshot clears
    a stale entry left by an earlier one rather than silently inheriting it.
    """
    archives = manifest.get("volume_archives") or []
    if not requested or not archives:
        return {PENDING_VOLUME_RESTORE_KEY: []}
    return {
        PENDING_VOLUME_RESTORE_KEY: [
            {
                "service": entry.get("service"),
                "target": entry.get("target"),
                "storage_key": entry.get("storage_key"),
                "sha256": entry.get("sha256"),
            }
            for entry in archives
            if entry.get("storage_key") and entry.get("target")
        ]
    }


def _service_manifest(service: LabServiceModel) -> dict[str, Any]:
    return {
        "name": service.name,
        "description": service.description,
        "image": service.image,
        "command": service.command,
        "entrypoint": service.entrypoint,
        "working_dir": service.working_dir,
        "user": service.user,
        "environment": service.environment,
        "ports": service.ports,
        "volumes": service.volumes,
        "networks": service.networks,
        "capabilities": service.capabilities,
        "healthcheck": service.healthcheck,
        "cpu_limit": service.cpu_limit,
        "memory_limit_mb": service.memory_limit_mb,
        "restart_policy": service.restart_policy,
        "position": service.position,
        "is_entrypoint": service.is_entrypoint,
    }


def _service_from_manifest(lab_id: uuid.UUID, entry: dict[str, Any]) -> LabServiceModel:
    return LabServiceModel(
        lab_id=lab_id,
        name=entry.get("name", "service"),
        description=entry.get("description"),
        image=entry.get("image", "alpine:latest"),
        command=entry.get("command"),
        entrypoint=entry.get("entrypoint"),
        working_dir=entry.get("working_dir"),
        user=entry.get("user"),
        environment=entry.get("environment") or {},
        ports=entry.get("ports") or [],
        volumes=entry.get("volumes") or [],
        networks=entry.get("networks") or [],
        capabilities=entry.get("capabilities") or {},
        healthcheck=entry.get("healthcheck") or {},
        cpu_limit=entry.get("cpu_limit"),
        memory_limit_mb=entry.get("memory_limit_mb"),
        restart_policy=entry.get("restart_policy", "unless-stopped"),
        position=entry.get("position", 0),
        is_entrypoint=entry.get("is_entrypoint", False),
    )
