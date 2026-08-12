# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Lab CRUD, search, cloning, templates and import/export.

Lifecycle orchestration (start/stop/sleep/resume) lives in
``app.services.lab_lifecycle``; snapshots live in ``app.services.snapshot_service``.
Splitting them keeps each module focused: this one never talks to Docker.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AlreadyExistsError, ConflictError, NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.core.metrics import set_lab_counts
from app.core.pagination import Page, PageParams
from app.core.permissions import Permission
from app.db.base import utcnow
from app.models.enums import AuditAction, LabStatus, LabVisibility, ServiceState
from app.models.lab import Lab, LabTemplate, Snapshot
from app.models.lab import LabService as LabServiceModel
from app.models.user import User
from app.repositories.lab import (
    LabRepository,
    LabServiceRepository,
    LabTemplateRepository,
    SnapshotRepository,
    TagRepository,
)
from app.schemas.common import slugify
from app.schemas.lab import (
    InstantiateTemplateRequest,
    LabCloneRequest,
    LabCreate,
    LabImportRequest,
    LabServiceCreate,
    LabServiceUpdate,
    LabTemplateCreate,
    LabUpdate,
)
from app.services import lab_state
from app.services.audit_service import EventRecorder, RequestContext

logger = get_logger(__name__)

EXPORT_FORMAT_VERSION = "1.0"

#: Service columns that hold a JSON list or object and are NOT NULL. They must
#: never be assigned None: the column would accept it as the JSON value `null`
#: rather than rejecting it, and every reader downstream expects a container.
_CONTAINER_COLUMNS: dict[str, type[list[Any]] | type[dict[str, Any]]] = {
    "ports": list,
    "volumes": list,
    "networks": list,
    "environment": dict,
    "capabilities": dict,
    "healthcheck": dict,
}


#: The same hazard on the lab itself.
_LAB_CONTAINER_COLUMNS: dict[str, type[list[Any]] | type[dict[str, Any]]] = {
    "config": dict,
    "networks_spec": list,
}


def _container_value(field: str, value: Any) -> list[Any] | dict[str, Any]:
    """Normalise a payload value for one of :data:`_CONTAINER_COLUMNS`.

    Accepts the empty case (``None``), already-plain JSON, and Pydantic models,
    and always returns a list or a dict.
    """
    empty = _CONTAINER_COLUMNS[field]
    if value is None:
        return empty()
    if isinstance(value, list):
        return [item if isinstance(item, dict) else item.model_dump() for item in value]
    if isinstance(value, dict):
        return value
    return value.model_dump() if hasattr(value, "model_dump") else empty()


class LabService:
    """Owns the lab definition — everything except runtime orchestration."""

    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.repo = LabRepository(session)
        self.services = LabServiceRepository(session)
        self.templates = LabTemplateRepository(session)
        self.snapshots = SnapshotRepository(session)
        self.tags = TagRepository(session)
        self.events = EventRecorder(session)

    # ------------------------------------------------------------ visibility
    @staticmethod
    def can_view(lab: Lab, user: User | None) -> bool:
        """Ownership + visibility check (the instance half of ADR-0007)."""
        if user is not None:
            if lab.owner_id == user.id:
                return True
            if user.has_permission(Permission.LAB_MANAGE_ALL):
                return True
            return lab.visibility in {LabVisibility.SHARED.value, LabVisibility.PUBLIC.value}
        return lab.visibility == LabVisibility.PUBLIC.value

    @staticmethod
    def can_modify(lab: Lab, user: User) -> bool:
        return lab.owner_id == user.id or user.has_permission(Permission.LAB_MANAGE_ALL)

    def ensure_can_view(self, lab: Lab, user: User | None) -> None:
        if not self.can_view(lab, user):
            # 404 rather than 403: revealing that a private lab exists is itself
            # an information leak.
            raise NotFoundError("Lab", lab.id)

    def ensure_can_modify(self, lab: Lab, user: User) -> None:
        self.ensure_can_view(lab, user)
        if not self.can_modify(lab, user):
            raise PermissionDeniedError(
                "You can only modify labs you own", required=Permission.LAB_MANAGE_ALL.value
            )

    # ------------------------------------------------------------------ read
    async def get(self, lab_id: uuid.UUID, *, user: User | None = None) -> Lab:
        lab = await self.repo.get_full(lab_id)
        if lab is None:
            raise NotFoundError("Lab", lab_id)
        self.ensure_can_view(lab, user)
        return lab

    async def get_by_slug(self, slug: str, *, user: User | None = None) -> Lab:
        lab = await self.repo.get_by_slug(slug)
        if lab is None:
            raise NotFoundError("Lab", slug)
        self.ensure_can_view(lab, user)
        return lab

    async def search(
        self,
        params: PageParams,
        *,
        user: User | None,
        status: list[str] | None = None,
        category: list[str] | None = None,
        difficulty: list[str] | None = None,
        tags: list[str] | None = None,
        owner_id: uuid.UUID | None = None,
        favorites_only: bool = False,
        include_archived: bool = True,
    ) -> Page[Lab]:
        can_see_all = bool(user and user.has_permission(Permission.LAB_MANAGE_ALL))
        return await self.repo.search(
            params,
            viewer_id=user.id if user else None,
            can_see_all=can_see_all,
            status=status,
            category=category,
            difficulty=difficulty,
            tags=tags,
            owner_id=owner_id,
            favorites_only=favorites_only,
            include_archived=include_archived,
        )

    async def status_counts(self, *, owner_id: uuid.UUID | None = None) -> dict[str, int]:
        counts = await self.repo.count_by_status(owner_id=owner_id)
        set_lab_counts(counts)
        return counts

    async def snapshot_count(self, lab_id: uuid.UUID) -> int:
        return await self.snapshots.count(lab_id=lab_id)

    # ----------------------------------------------------------------- slugs
    async def _unique_slug(self, desired: str | None, *, fallback: str) -> str:
        """Produce a slug that is not already taken.

        Uniqueness is checked against *all* rows including soft-deleted ones, so
        restoring a deleted lab can never collide with a newer one.
        """
        base = slugify(desired or fallback)
        if not await self.repo.slug_exists(base):
            return base
        for suffix in range(2, 100):
            candidate = f"{base}-{suffix}"
            if not await self.repo.slug_exists(candidate):
                return candidate
        return f"{base}-{uuid.uuid4().hex[:8]}"

    # ---------------------------------------------------------------- create
    async def create(
        self,
        payload: LabCreate,
        *,
        owner: User,
        request: RequestContext | None = None,
    ) -> Lab:
        slug = await self._unique_slug(payload.slug, fallback=payload.name)
        if payload.slug and slug != slugify(payload.slug):
            raise AlreadyExistsError("Lab", "slug", payload.slug)

        template_id: uuid.UUID | None = None
        if payload.template_id:
            template = await self.templates.get(_as_uuid(payload.template_id, "template_id"))
            if template is None:
                raise NotFoundError("Lab template", payload.template_id)
            template_id = template.id
            await self.templates.increment_usage(template.id)

        # Tags are resolved *before* the Lab is constructed and passed to the
        # constructor. Assigning to `lab.tags` after a flush would make
        # SQLAlchemy load the existing collection first, which is lazy IO and
        # raises MissingGreenlet under asyncio.
        tags = await self.tags.get_or_create_many(payload.tags) if payload.tags else []

        lab = Lab(
            slug=slug,
            name=payload.name,
            description=payload.description,
            objective=payload.objective,
            status=LabStatus.DRAFT.value,
            category=payload.category.value,
            difficulty=payload.difficulty.value,
            visibility=payload.visibility.value,
            owner_id=owner.id,
            template_id=template_id,
            cpu_limit=payload.cpu_limit,
            memory_limit_mb=payload.memory_limit_mb,
            disk_limit_mb=payload.disk_limit_mb,
            auto_sleep_minutes=payload.auto_sleep_minutes,
            config=payload.config,
            # Stored as plain dicts: the lifecycle service reads this without
            # the schema layer, and the column is JSON either way.
            networks_spec=[entry.model_dump() for entry in payload.networks_spec],
            last_activity_at=utcnow(),
            tags=tags,
        )
        self.session.add(lab)
        await self.session.flush()

        for index, service in enumerate(payload.services):
            self.session.add(self._build_service(lab.id, service, default_position=index))
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.LAB_CREATED,
            verb="created",
            summary=f"{owner.display_name} created lab '{lab.name}'",
            actor=owner,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="flask",
            context={"slug": lab.slug, "services": len(payload.services)},
            request=request,
        )
        return await self.repo.get_full(lab.id) or lab

    @staticmethod
    def _build_service(
        lab_id: uuid.UUID, payload: LabServiceCreate, *, default_position: int = 0
    ) -> LabServiceModel:
        return LabServiceModel(
            lab_id=lab_id,
            name=payload.name,
            description=payload.description,
            image=payload.image,
            command=payload.command,
            entrypoint=payload.entrypoint,
            working_dir=payload.working_dir,
            user=payload.user,
            environment=payload.environment,
            ports=[port.model_dump() for port in payload.ports],
            volumes=[volume.model_dump() for volume in payload.volumes],
            networks=payload.networks,
            capabilities=payload.capabilities.model_dump(),
            healthcheck=payload.healthcheck.model_dump() if payload.healthcheck else {},
            cpu_limit=payload.cpu_limit,
            memory_limit_mb=payload.memory_limit_mb,
            restart_policy=payload.restart_policy.value,
            position=payload.position or default_position,
            is_entrypoint=payload.is_entrypoint,
        )

    # ---------------------------------------------------------------- update
    async def update(
        self,
        lab: Lab,
        payload: LabUpdate,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Lab:
        self.ensure_can_modify(lab, actor)
        lab_state.ensure_editable(lab.status_enum)

        data = payload.model_dump(exclude_unset=True)
        tags = data.pop("tags", None)

        # `exclude_unset` cascades into nested models, which would store a
        # partial network declaration and make the stored shape depend on which
        # fields the caller happened to send. Re-dump it in full.
        if payload.networks_spec is not None:
            data["networks_spec"] = [entry.model_dump() for entry in payload.networks_spec]

        for field, value in data.items():
            if field in _LAB_CONTAINER_COLUMNS:
                # Same reasoning as `update_service`: `config` and
                # `networks_spec` are NOT NULL JSON columns, so assigning None
                # stores the JSON value `null` rather than being rejected, and
                # every reader afterwards expects a container.
                setattr(lab, field, _LAB_CONTAINER_COLUMNS[field]() if value is None else value)
            else:
                setattr(lab, field, value.value if hasattr(value, "value") else value)
        if tags is not None:
            lab.tags = await self.tags.get_or_create_many(tags)

        lab.revision += 1
        lab.last_activity_at = utcnow()
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.LAB_UPDATED,
            verb="updated",
            summary=f"{actor.display_name} updated lab '{lab.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="pencil",
            context={"fields": sorted(data), "revision": lab.revision},
            request=request,
        )
        return await self.repo.get_full(lab.id) or lab

    # ---------------------------------------------------------------- delete
    async def delete(
        self,
        lab: Lab,
        *,
        actor: User,
        hard: bool = False,
        request: RequestContext | None = None,
    ) -> None:
        self.ensure_can_modify(lab, actor)
        lab_state.ensure_deletable(lab.status_enum)

        name = lab.name
        await self.repo.delete(lab, hard=hard)
        await self.events.emit(
            action=AuditAction.LAB_DELETED,
            verb="deleted",
            summary=f"{actor.display_name} {'permanently deleted' if hard else 'deleted'} lab '{name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=name,
            icon="trash",
            severity="warning",
            request=request,
        )

    async def restore(
        self, lab_id: uuid.UUID, *, actor: User, request: RequestContext | None = None
    ) -> Lab:
        lab = await self.repo.get(lab_id, include_deleted=True)
        if lab is None:
            raise NotFoundError("Lab", lab_id)
        if not lab.is_deleted:
            raise ConflictError("This lab is not deleted")
        self.ensure_can_modify(lab, actor)

        await self.repo.restore(lab)
        await self.events.emit(
            action=AuditAction.LAB_RESTORED,
            verb="restored",
            summary=f"{actor.display_name} restored lab '{lab.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="rotate-ccw",
            request=request,
        )
        return lab

    # ----------------------------------------------------------------- clone
    async def clone(
        self,
        lab: Lab,
        payload: LabCloneRequest,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Lab:
        """Duplicate a lab definition.

        The clone always starts in DRAFT regardless of the source's state — a
        clone owns no containers, so any other status would be a lie.
        """
        self.ensure_can_view(lab, actor)

        name = payload.name or f"{lab.name} (copy)"
        slug = await self._unique_slug(payload.slug, fallback=name)

        # Resolved before construction — see the note in `create`.
        tags = (
            await self.tags.get_or_create_many([tag.name for tag in lab.tags])
            if (payload.copy_tags and lab.tags)
            else []
        )

        clone = Lab(
            slug=slug,
            name=name,
            description=lab.description,
            objective=lab.objective,
            status=LabStatus.DRAFT.value,
            category=lab.category,
            difficulty=lab.difficulty,
            visibility=LabVisibility.PRIVATE.value,  # never inherit broader visibility
            owner_id=actor.id,
            template_id=lab.template_id,
            cloned_from_id=lab.id,
            cpu_limit=lab.cpu_limit,
            memory_limit_mb=lab.memory_limit_mb,
            disk_limit_mb=lab.disk_limit_mb,
            auto_sleep_minutes=lab.auto_sleep_minutes,
            config=dict(lab.config),
            last_activity_at=utcnow(),
            tags=tags,
        )
        self.session.add(clone)
        await self.session.flush()

        source_services = await self.services.list_for_lab(lab.id)
        for service in source_services:
            self.session.add(
                LabServiceModel(
                    lab_id=clone.id,
                    name=service.name,
                    description=service.description,
                    image=service.image,
                    command=service.command,
                    entrypoint=service.entrypoint,
                    working_dir=service.working_dir,
                    user=service.user,
                    environment=dict(service.environment),
                    ports=list(service.ports),
                    volumes=list(service.volumes),
                    networks=list(service.networks),
                    capabilities=dict(service.capabilities),
                    healthcheck=dict(service.healthcheck),
                    cpu_limit=service.cpu_limit,
                    memory_limit_mb=service.memory_limit_mb,
                    restart_policy=service.restart_policy,
                    position=service.position,
                    is_entrypoint=service.is_entrypoint,
                    # Runtime identifiers are deliberately NOT copied.
                )
            )

        await self.session.flush()

        await self.events.emit(
            action=AuditAction.LAB_CLONED,
            verb="cloned",
            summary=f"{actor.display_name} cloned '{lab.name}' into '{clone.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=clone.id,
            resource_label=clone.name,
            icon="copy",
            context={"source_lab_id": str(lab.id), "services": len(source_services)},
            request=request,
        )
        return await self.repo.get_full(clone.id) or clone

    # ------------------------------------------------------------- favorites
    async def set_favorite(self, lab: Lab, user: User, *, favorite: bool) -> bool:
        self.ensure_can_view(lab, user)
        return await self.repo.set_favorite(lab.id, user.id, favorite=favorite)

    async def favorite_map(self, labs: list[Lab], user: User | None) -> set[uuid.UUID]:
        if user is None or not labs:
            return set()
        return await self.repo.favorite_ids_for(user.id, [lab.id for lab in labs])

    # -------------------------------------------------------------- services
    async def add_service(
        self,
        lab: Lab,
        payload: LabServiceCreate,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> LabServiceModel:
        self.ensure_can_modify(lab, actor)
        lab_state.ensure_editable(lab.status_enum)

        existing = await self.services.list_for_lab(lab.id)
        if any(service.name == payload.name for service in existing):
            raise AlreadyExistsError("Service", "name", payload.name)

        service = self._build_service(lab.id, payload, default_position=len(existing))
        self.session.add(service)
        lab.revision += 1
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.LAB_UPDATED,
            verb="added a service to",
            summary=f"{actor.display_name} added service '{service.name}' to lab '{lab.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="box",
            request=request,
        )
        return service

    async def update_service(
        self,
        lab: Lab,
        service_id: uuid.UUID,
        payload: LabServiceUpdate,
        *,
        actor: User,
    ) -> LabServiceModel:
        self.ensure_can_modify(lab, actor)
        lab_state.ensure_editable(lab.status_enum)

        service = await self.services.get(service_id)
        if service is None or service.lab_id != lab.id:
            raise NotFoundError("Lab service", service_id)

        data = payload.model_dump(exclude_unset=True)
        for field, value in data.items():
            if field in _CONTAINER_COLUMNS:
                # An explicit `null` means "clear this", which for a column that
                # holds a list or an object is the empty one — never None.
                #
                # The previous guards read `... and value is not None`, which
                # skipped the conversion but then fell through to the plain
                # `setattr` below and assigned None anyway. The NOT NULL
                # constraint does not catch it: these are JSON columns, so None
                # is serialised to the JSON value `null`, which is a legitimate
                # value for the column. It is stored, read back as None, and the
                # response model — which declares a dict — rejects it with a
                # 500. The UI's edit form sends `healthcheck: null` whenever no
                # healthcheck is configured, so saving any service from the
                # browser failed.
                setattr(service, field, _container_value(field, value))
            else:
                setattr(service, field, value.value if hasattr(value, "value") else value)

        lab.revision += 1
        await self.session.flush()
        return service

    async def delete_service(self, lab: Lab, service_id: uuid.UUID, *, actor: User) -> None:
        self.ensure_can_modify(lab, actor)
        lab_state.ensure_editable(lab.status_enum)

        service = await self.services.get(service_id)
        if service is None or service.lab_id != lab.id:
            raise NotFoundError("Lab service", service_id)

        await self.services.delete(service, hard=True)
        lab.revision += 1
        await self.session.flush()

    # ------------------------------------------------------------- templates
    async def list_templates(
        self,
        params: PageParams,
        *,
        category: str | None = None,
        difficulty: str | None = None,
        tag: str | None = None,
        attack: str | None = None,
        query: str | None = None,
    ) -> Page[LabTemplate]:
        return await self.templates.search_templates(
            params,
            category=category,
            difficulty=difficulty,
            tag=tag,
            attack=attack,
            query=query,
        )

    async def attack_coverage(self) -> dict[str, Any]:
        """Which ATT&CK techniques the available templates exercise.

        Counted over *templates*, not labs: the question a learner asks is
        "what can I practise here", and a technique covered by a template they
        have not instantiated yet is still covered.
        """
        templates = await self.templates.list_all()
        techniques: dict[str, list[dict[str, str]]] = {}
        for template in templates:
            for technique in template.attack or []:
                techniques.setdefault(str(technique), []).append(
                    {"slug": template.slug, "name": template.name}
                )

        return {
            "techniques": [
                {"technique_id": technique, "count": len(entries), "templates": entries}
                for technique, entries in sorted(techniques.items())
            ],
            "technique_count": len(techniques),
            "template_count": len(templates),
            "templates_tagged": sum(1 for t in templates if t.attack),
        }

    async def get_template(self, template_id: uuid.UUID) -> LabTemplate:
        template = await self.templates.get(template_id)
        if template is None:
            raise NotFoundError("Lab template", template_id)
        return template

    async def create_template(
        self, payload: LabTemplateCreate, *, actor: User, request: RequestContext | None = None
    ) -> LabTemplate:
        slug = slugify(payload.slug or payload.name)
        if await self.templates.get_by_slug(slug):
            raise AlreadyExistsError("Lab template", "slug", slug)

        template = LabTemplate(
            slug=slug,
            name=payload.name,
            summary=payload.summary,
            description=payload.description,
            category=payload.category.value,
            difficulty=payload.difficulty.value,
            icon=payload.icon,
            version=payload.version,
            author=actor.display_name,
            spec=payload.spec,
            estimated_memory_mb=payload.estimated_memory_mb,
            estimated_duration_minutes=payload.estimated_duration_minutes,
            is_builtin=False,
        )
        self.session.add(template)
        await self.session.flush()
        return template

    async def instantiate_template(
        self,
        template: LabTemplate,
        payload: InstantiateTemplateRequest,
        *,
        owner: User,
        request: RequestContext | None = None,
    ) -> Lab:
        """Create a lab from a template.

        The template spec is validated through the same ``LabCreate`` schema the
        public API uses, so a malformed template fails with the same clear
        errors a malformed request would.
        """
        spec: dict[str, Any] = dict(template.spec or {})
        spec.update(payload.overrides or {})
        spec["name"] = payload.name or spec.get("name") or template.name
        spec["slug"] = payload.slug or None
        spec["visibility"] = payload.visibility.value
        spec.pop("template_id", None)

        # The guided-lab fields sit at the top of a template spec because that
        # is where an author writing a `lab.json` by hand expects them. `LabCreate`
        # forbids unknown keys, so move them into `config` — which the lab model
        # already carries, and which export/import already round-trips. A lab
        # therefore keeps its brief and its check even after the template it came
        # from is edited or deleted.
        config = dict(spec.get("config") or {})
        for field in ("brief_markdown", "success_check"):
            value = spec.pop(field, None)
            if value is not None:
                config[field] = value
        if config:
            spec["config"] = config

        create_payload = LabCreate.model_validate(spec)
        create_payload = create_payload.model_copy(update={"template_id": str(template.id)})
        lab = await self.create(create_payload, owner=owner, request=request)

        await self.events.activity.record(
            "instantiated",
            f"{owner.display_name} created lab '{lab.name}' from template '{template.name}'",
            actor=owner,
            object_type="lab",
            object_id=lab.id,
            object_label=lab.name,
            icon="layout-template",
        )
        return lab

    # ------------------------------------------------------ import / export
    async def export(
        self, lab: Lab, *, actor: User, request: RequestContext | None = None
    ) -> dict[str, Any]:
        """Produce a portable, self-contained lab definition.

        Runtime identifiers (container ids, Docker network ids) are excluded —
        they are meaningless on another host and would be misleading on import.
        """
        self.ensure_can_view(lab, actor)
        services = await self.services.list_for_lab(lab.id)

        document: dict[str, Any] = {
            "format_version": EXPORT_FORMAT_VERSION,
            "exported_at": utcnow(),
            "exported_by": actor.username,
            "lab": {
                "name": lab.name,
                "slug": lab.slug,
                "description": lab.description,
                "objective": lab.objective,
                "category": lab.category,
                "difficulty": lab.difficulty,
                "visibility": lab.visibility,
                "cpu_limit": lab.cpu_limit,
                "memory_limit_mb": lab.memory_limit_mb,
                "disk_limit_mb": lab.disk_limit_mb,
                "auto_sleep_minutes": lab.auto_sleep_minutes,
                "config": lab.config,
            },
            "services": [
                {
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
                for service in services
            ],
            "networks": [],
            "tags": [tag.name for tag in lab.tags],
        }
        document["checksum"] = _document_checksum(document)

        await self.events.emit(
            action=AuditAction.LAB_EXPORTED,
            verb="exported",
            summary=f"{actor.display_name} exported lab '{lab.name}'",
            actor=actor,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="download",
            request=request,
        )
        return document

    async def import_lab(
        self, payload: LabImportRequest, *, owner: User, request: RequestContext | None = None
    ) -> Lab:
        """Recreate a lab from an exported document."""
        lab_data = dict(payload.lab)
        lab_data["name"] = payload.new_name or lab_data.get("name") or "Imported lab"
        # The exported slug is deliberately dropped unless the caller supplies a
        # replacement. An import creates a *new* lab, so its slug is derived
        # from the name and de-duplicated — reusing the original would collide
        # whenever a lab is re-imported onto the installation it came from.
        lab_data["slug"] = payload.new_slug
        lab_data["services"] = payload.services
        lab_data["tags"] = payload.tags or lab_data.get("tags", [])
        # An import must never silently publish a lab to other users.
        lab_data["visibility"] = LabVisibility.PRIVATE.value
        lab_data.pop("template_id", None)

        create_payload = LabCreate.model_validate(lab_data)
        lab = await self.create(create_payload, owner=owner, request=request)

        await self.events.emit(
            action=AuditAction.LAB_IMPORTED,
            verb="imported",
            summary=f"{owner.display_name} imported lab '{lab.name}'",
            actor=owner,
            resource_type="lab",
            resource_id=lab.id,
            resource_label=lab.name,
            icon="upload",
            context={"format_version": payload.format_version, "services": len(payload.services)},
            request=request,
        )
        return lab

    # ---------------------------------------------------------- serialisation
    async def to_summary_dict(
        self, lab: Lab, *, favorite_ids: set[uuid.UUID] | None = None
    ) -> dict[str, Any]:
        return {
            "id": str(lab.id),
            "slug": lab.slug,
            "name": lab.name,
            "description": lab.description,
            "status": lab.status,
            "status_message": lab.status_message,
            "category": lab.category,
            "difficulty": lab.difficulty,
            "visibility": lab.visibility,
            "owner_id": str(lab.owner_id),
            "owner_username": lab.owner.username if lab.owner else None,
            "service_count": len(lab.services),
            "tags": [tag.name for tag in lab.tags],
            "is_favorite": lab.id in (favorite_ids or set()),
            "memory_limit_mb": lab.memory_limit_mb,
            "cpu_limit": lab.cpu_limit,
            "last_activity_at": lab.last_activity_at,
            "created_at": lab.created_at,
            "updated_at": lab.updated_at,
        }

    async def to_detail_dict(self, lab: Lab, *, user: User | None = None) -> dict[str, Any]:
        favorite_ids = await self.favorite_map([lab], user)
        summary = await self.to_summary_dict(lab, favorite_ids=favorite_ids)
        summary.update(
            {
                "objective": lab.objective,
                "template_id": str(lab.template_id) if lab.template_id else None,
                "cloned_from_id": str(lab.cloned_from_id) if lab.cloned_from_id else None,
                "disk_limit_mb": lab.disk_limit_mb,
                "auto_sleep_minutes": lab.auto_sleep_minutes,
                "started_at": lab.started_at,
                "stopped_at": lab.stopped_at,
                "slept_at": lab.slept_at,
                "archived_at": lab.archived_at,
                "total_runtime_seconds": lab.total_runtime_seconds,
                "revision": lab.revision,
                "config": lab.config,
                "networks_spec": list(lab.networks_spec or []),
                "services": [_service_to_dict(service, lab) for service in lab.services],
                "snapshot_count": await self.snapshot_count(lab.id),
                "allowed_actions": [a.value for a in lab_state.allowed_actions(lab.status_enum)],
            }
        )
        return summary


def _service_endpoints(service: LabServiceModel, lab: Lab) -> list[dict[str, Any]]:
    """Addresses this service is actually reachable on, right now.

    Computed server-side, deliberately. Whether a published port works depends
    on whether the network carrying it is routed — the same coupling ADR-0033's
    start-time guard exists to enforce — and that rule must have exactly one
    implementation. A UI that decided for itself would eventually offer a link
    to a port on an internal network, which Docker accepts and then never
    routes: the precise "reports success, does nothing" failure the guard was
    written to prevent.

    Three conditions, all required:

    * the service is running — a mapping on a stopped container answers nothing;
    * a host port is published — a container-only port is not reachable outside
      the lab network;
    * every network the service is on is routed — one internal network is
      enough for Docker to drop the mapping.
    """
    if service.state != ServiceState.RUNNING.value:
        return []

    declared = {
        str(entry.get("name")): bool(entry.get("internal", True))
        for entry in (lab.networks_spec or [])
        if isinstance(entry, dict)
    }
    # An undeclared network is isolated; that is the platform's default posture.
    attached = service.networks or ["default"]
    if any(declared.get(name, True) for name in attached):
        return []

    endpoints: list[dict[str, Any]] = []
    for port in service.ports or []:
        host_port = port.get("host")
        if not host_port:
            continue
        protocol = str(port.get("protocol") or "tcp")
        if protocol != "tcp":
            # Only TCP is meaningfully openable in a browser.
            continue
        endpoints.append(
            {
                "url": f"http://localhost:{host_port}",
                "host_port": host_port,
                "container_port": port.get("container"),
                "protocol": protocol,
            }
        )
    return endpoints


def _service_to_dict(service: LabServiceModel, lab: Lab | None = None) -> dict[str, Any]:
    return {
        "endpoints": _service_endpoints(service, lab) if lab is not None else [],
        "id": str(service.id),
        "lab_id": str(service.lab_id),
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
        "container_id": service.container_id,
        "container_name": service.container_name,
        "state": service.state,
        "health": service.health,
        "last_started_at": service.last_started_at,
        "last_exit_code": service.last_exit_code,
        "created_at": service.created_at,
        "updated_at": service.updated_at,
    }


def _document_checksum(document: dict[str, Any]) -> str:
    """Stable checksum over the export payload, excluding the checksum itself."""
    payload = {k: v for k, v in document.items() if k != "checksum"}
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _as_uuid(value: str, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise NotFoundError(field, value) from exc


def snapshot_summary(snapshot: Snapshot) -> dict[str, Any]:
    """Shared serialiser so snapshot payloads match across endpoints."""
    return {
        "id": str(snapshot.id),
        "lab_id": str(snapshot.lab_id),
        "name": snapshot.name,
        "description": snapshot.description,
        "kind": snapshot.kind,
        "status": snapshot.status,
        "status_message": snapshot.status_message,
        "lab_status_at_capture": snapshot.lab_status_at_capture,
        "size_bytes": snapshot.size_bytes,
        "checksum": snapshot.checksum,
        "created_by_id": str(snapshot.created_by_id) if snapshot.created_by_id else None,
        "restored_at": snapshot.restored_at,
        "restore_count": snapshot.restore_count,
        "created_at": snapshot.created_at,
        # Surfaced on the summary, not just the detail: whether a snapshot holds
        # your data is the first thing anyone wants to know from a list of them,
        # and "restore this one" is irreversible enough to be worth knowing
        # before opening it.
        "captures_volume_data": bool((snapshot.manifest or {}).get("captures_volume_data")),
        "volume_archive_count": len((snapshot.manifest or {}).get("volume_archives") or []),
    }


def parse_datetime(value: str | datetime | None) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
