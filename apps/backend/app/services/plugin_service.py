# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Plugin registry service: install, enable, disable, remove, marketplace.

Bridges the on-disk :class:`~app.plugins.loader.PluginLoader` and the ``plugins``
table. The database holds *intent* (which plugins should be active); the loader
holds *reality* (which are live in this process).
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AlreadyExistsError, ConflictError, NotFoundError, PluginError
from app.core.logging import get_logger
from app.core.pagination import Page, PageParams
from app.db.base import utcnow
from app.models.enums import AuditAction, LabCategory, LabDifficulty, PluginStatus
from app.models.lab import LabTemplate
from app.models.plugin import Plugin
from app.models.user import User
from app.plugins.loader import PluginLoader, get_plugin_loader
from app.repositories.infrastructure import PluginRepository
from app.repositories.lab import LabTemplateRepository
from app.schemas.common import slugify
from app.schemas.plugin import PluginInstallRequest, PluginManifest
from app.services.audit_service import EventRecorder, RequestContext

logger = get_logger(__name__)


class PluginService:
    """Manages the plugin lifecycle."""

    def __init__(
        self,
        session: AsyncSession,
        loader: PluginLoader | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.loader = loader or get_plugin_loader()
        self.repo = PluginRepository(session)
        self.templates = LabTemplateRepository(session)
        self.events = EventRecorder(session)

    # ------------------------------------------------------------------ read
    async def get(self, plugin_id: uuid.UUID) -> Plugin:
        plugin = await self.repo.get(plugin_id)
        if plugin is None:
            raise NotFoundError("Plugin", plugin_id)
        return plugin

    async def get_by_slug(self, slug: str) -> Plugin:
        plugin = await self.repo.get_by_slug(slug)
        if plugin is None:
            raise NotFoundError("Plugin", slug)
        return plugin

    async def list_plugins(
        self, params: PageParams, *, enabled: bool | None = None, status: str | None = None
    ) -> Page[Plugin]:
        return await self.repo.paginate(params, enabled=enabled, status=status)

    async def counts(self) -> dict[str, int]:
        return await self.repo.count_by_status()

    def discover(self) -> dict[str, Any]:
        """Scan the plugins directory without touching the database."""
        entries = self.loader.discover()
        return {
            "plugins_dir": str(self.loader.plugins_dir),
            "entries": [
                {
                    "directory": entry.directory,
                    "slug": entry.manifest.slug if entry.manifest else None,
                    "name": entry.manifest.name if entry.manifest else None,
                    "version": entry.manifest.version if entry.manifest else None,
                    "description": entry.manifest.description if entry.manifest else None,
                    "installed": False,  # filled in by the endpoint
                    "valid": entry.valid,
                    "error": entry.error,
                }
                for entry in entries
            ],
            "scanned_at": utcnow(),
        }

    # --------------------------------------------------------------- install
    async def install(
        self,
        payload: PluginInstallRequest,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Plugin:
        """Register a plugin directory in the database.

        Installation is purely a registry operation — the code is already on
        disk. Enabling it is a separate, explicit step (ADR-0013).
        """
        path = self.loader.resolve_plugin_path(payload.directory)
        if not path.is_dir():
            raise NotFoundError("Plugin directory", payload.directory)

        manifest = self.loader.read_manifest(path)

        existing = await self.repo.get_by_slug(manifest.slug, include_deleted=True)
        if existing is not None and not existing.is_deleted:
            raise AlreadyExistsError("Plugin", "slug", manifest.slug)

        plugin = existing or Plugin(slug=manifest.slug, install_path=str(path))
        plugin.deleted_at = None
        plugin.name = manifest.name
        plugin.version = manifest.version
        plugin.description = manifest.description
        plugin.author = manifest.author
        plugin.homepage = manifest.homepage
        plugin.license = manifest.license
        plugin.icon = manifest.icon
        plugin.install_path = str(path)
        plugin.manifest = manifest.model_dump(mode="json")
        plugin.capabilities = [c.value for c in manifest.capabilities]
        plugin.settings = dict(manifest.default_settings)
        plugin.api_version = manifest.api_version
        plugin.checksum = _manifest_checksum(manifest)
        plugin.status = PluginStatus.INSTALLED.value
        plugin.enabled = False
        plugin.installed_at = utcnow()
        plugin.load_error = None
        plugin.source = "local"

        if existing is None:
            self.session.add(plugin)
        await self.session.flush()

        await self._sync_lab_templates(plugin, manifest)

        await self.events.emit(
            action=AuditAction.PLUGIN_INSTALLED,
            verb="installed a plugin",
            summary=f"{actor.display_name} installed plugin '{plugin.name}' v{plugin.version}",
            actor=actor,
            resource_type="plugin",
            resource_id=plugin.id,
            resource_label=plugin.slug,
            icon="puzzle",
            context={"capabilities": plugin.capabilities},
            request=request,
        )

        if payload.enable:
            await self.enable(plugin, actor=actor, request=request)
        return plugin

    # ---------------------------------------------------------------- toggle
    async def enable(
        self, plugin: Plugin, *, actor: User, request: RequestContext | None = None
    ) -> Plugin:
        """Enable and load a plugin into the running process."""
        if not self.settings.plugins_enabled:
            raise ConflictError("The plugin system is disabled (CYBERFORGE_PLUGINS_ENABLED=false).")

        directory = _directory_of(plugin, self.loader)
        loaded = self.loader.load(directory, settings_override=plugin.settings)

        if not loaded.ok:
            plugin.status = PluginStatus.ERROR.value
            plugin.enabled = False
            plugin.load_error = loaded.error
            await self.session.flush()
            raise PluginError(
                f"Plugin '{plugin.slug}' could not be loaded: {loaded.error}",
                code="plugin_load_failed",
            )

        plugin.enabled = True
        plugin.status = PluginStatus.ACTIVE.value
        plugin.load_error = None
        plugin.last_loaded_at = utcnow()
        plugin.load_count += 1
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.PLUGIN_ENABLED,
            verb="enabled a plugin",
            summary=f"{actor.display_name} enabled plugin '{plugin.name}'",
            actor=actor,
            resource_type="plugin",
            resource_id=plugin.id,
            resource_label=plugin.slug,
            icon="puzzle",
            request=request,
        )
        return plugin

    async def disable(
        self, plugin: Plugin, *, actor: User, request: RequestContext | None = None
    ) -> tuple[Plugin, bool]:
        """Disable a plugin.

        Returns ``(plugin, restart_required)``. Routes a plugin already mounted
        on the ASGI app cannot be removed at runtime, so when the plugin had
        routes the caller is told a restart is needed rather than being led to
        believe the endpoints are gone.
        """
        loaded = self.loader.get(plugin.slug)
        had_routes = bool(loaded and loaded.routes)
        self.loader.unload(plugin.slug)

        plugin.enabled = False
        plugin.status = PluginStatus.DISABLED.value
        await self.session.flush()

        await self.events.emit(
            action=AuditAction.PLUGIN_DISABLED,
            verb="disabled a plugin",
            summary=f"{actor.display_name} disabled plugin '{plugin.name}'",
            actor=actor,
            resource_type="plugin",
            resource_id=plugin.id,
            resource_label=plugin.slug,
            icon="puzzle",
            severity="warning",
            request=request,
        )
        return plugin, had_routes

    # ---------------------------------------------------------------- remove
    async def remove(
        self,
        plugin: Plugin,
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> None:
        """Unregister a plugin. Files on disk are never deleted.

        Deleting a user's files is not something a registry operation should do
        silently; removing the directory is left to the operator.
        """
        self.loader.unload(plugin.slug)
        await self.templates.delete_for_plugin(plugin.slug)

        slug = plugin.slug
        await self.repo.delete(plugin)

        await self.events.emit(
            action=AuditAction.PLUGIN_REMOVED,
            verb="removed a plugin",
            summary=(
                f"{actor.display_name} removed plugin '{slug}' from the registry "
                "(files on disk were left in place)"
            ),
            actor=actor,
            resource_type="plugin",
            resource_id=plugin.id,
            resource_label=slug,
            icon="trash",
            severity="warning",
            request=request,
        )

    # -------------------------------------------------------------- settings
    async def update_settings(
        self,
        plugin: Plugin,
        settings: dict[str, Any],
        *,
        actor: User,
        request: RequestContext | None = None,
    ) -> Plugin:
        plugin.settings = settings
        await self.session.flush()
        await self.events.audit.record(
            AuditAction.PLUGIN_UPDATED,
            actor=actor,
            resource_type="plugin",
            resource_id=plugin.id,
            resource_label=plugin.slug,
            message="Plugin settings updated",
            context={"keys": sorted(settings)},
            request=request,
        )
        return plugin

    async def check_for_update(self, plugin: Plugin) -> Plugin:
        """Re-read the on-disk manifest and record a newer version if present.

        This is the whole update-detection story in v1: no remote repository is
        contacted (ADR-0013). Dropping a newer version of a plugin directory in
        place makes the update visible here.
        """
        try:
            directory = _directory_of(plugin, self.loader)
            manifest = self.loader.read_manifest(self.loader.resolve_plugin_path(directory))
        except (PluginError, NotFoundError) as exc:
            plugin.status = PluginStatus.ERROR.value
            plugin.load_error = str(getattr(exc, "detail", exc))
            await self.session.flush()
            return plugin

        plugin.available_version = manifest.version
        await self.session.flush()
        return plugin

    async def apply_update(
        self, plugin: Plugin, *, actor: User, request: RequestContext | None = None
    ) -> Plugin:
        """Re-read the manifest and reload the plugin from disk."""
        directory = _directory_of(plugin, self.loader)
        manifest = self.loader.read_manifest(self.loader.resolve_plugin_path(directory))
        previous = plugin.version

        was_enabled = plugin.enabled
        self.loader.unload(plugin.slug)

        plugin.name = manifest.name
        plugin.version = manifest.version
        plugin.description = manifest.description
        plugin.manifest = manifest.model_dump(mode="json")
        plugin.capabilities = [c.value for c in manifest.capabilities]
        plugin.api_version = manifest.api_version
        plugin.checksum = _manifest_checksum(manifest)
        plugin.available_version = None
        await self.session.flush()

        await self._sync_lab_templates(plugin, manifest)

        if was_enabled:
            await self.enable(plugin, actor=actor, request=request)

        await self.events.emit(
            action=AuditAction.PLUGIN_UPDATED,
            verb="updated a plugin",
            summary=(
                f"{actor.display_name} updated plugin '{plugin.name}' "
                f"from {previous} to {plugin.version}"
            ),
            actor=actor,
            resource_type="plugin",
            resource_id=plugin.id,
            resource_label=plugin.slug,
            icon="puzzle",
            request=request,
        )
        return plugin

    # ------------------------------------------------------- lab templates --
    async def _sync_lab_templates(self, plugin: Plugin, manifest: PluginManifest) -> int:
        """Register lab templates a plugin contributes.

        Existing plugin-owned templates are replaced so a plugin update cannot
        leave stale entries behind.
        """
        if not manifest.lab_templates:
            return 0

        await self.templates.delete_for_plugin(manifest.slug)
        created = 0
        for entry in manifest.lab_templates:
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            slug = slugify(str(entry.get("slug") or f"{manifest.slug}-{name}"))
            if await self.templates.get_by_slug(slug):
                continue

            self.session.add(
                LabTemplate(
                    slug=slug,
                    name=name,
                    summary=entry.get("summary"),
                    description=entry.get("description"),
                    category=_safe_enum(entry.get("category"), LabCategory, LabCategory.GENERAL),
                    difficulty=_safe_enum(
                        entry.get("difficulty"), LabDifficulty, LabDifficulty.BEGINNER
                    ),
                    icon=entry.get("icon"),
                    version=str(entry.get("version") or manifest.version),
                    author=manifest.author,
                    spec=entry.get("spec") or {},
                    estimated_memory_mb=entry.get("estimated_memory_mb"),
                    estimated_duration_minutes=entry.get("estimated_duration_minutes"),
                    is_builtin=False,
                    source_plugin=manifest.slug,
                )
            )
            created += 1

        await self.session.flush()
        if created:
            logger.info("plugin_templates_registered", plugin=manifest.slug, count=created)
        return created

    # ----------------------------------------------------------- marketplace
    async def marketplace(self) -> dict[str, Any]:
        """Local-only marketplace listing (ADR-0013).

        Entries come from the plugins directory. ``remote_enabled`` is always
        false — no network request is made, and the response says so rather
        than implying an unavailable catalogue.
        """
        installed = {plugin.slug: plugin for plugin in await self.repo.list_all(limit=500)}
        entries: list[dict[str, Any]] = []

        for discovered in self.loader.discover():
            manifest = discovered.manifest
            if manifest is None:
                continue
            existing = installed.get(manifest.slug)
            entries.append(
                {
                    "slug": manifest.slug,
                    "name": manifest.name,
                    "version": manifest.version,
                    "description": manifest.description,
                    "author": manifest.author,
                    "icon": manifest.icon,
                    "capabilities": [c.value for c in manifest.capabilities],
                    "installed": existing is not None,
                    "installed_version": existing.version if existing else None,
                    "update_available": bool(existing and existing.version != manifest.version),
                    "source": "local",
                    "tags": [],
                }
            )

        return {
            "entries": entries,
            "total": len(entries),
            "source": "local",
            "remote_enabled": False,
            "generated_at": utcnow(),
        }

    # --------------------------------------------------------------- startup
    async def autoload_enabled(self) -> int:
        """Load every plugin marked enabled. Called during startup.

        Failures are recorded on the row and never abort startup — one broken
        plugin must not make the platform unbootable.
        """
        if not (self.settings.plugins_enabled and self.settings.plugins_autoload):
            return 0

        loaded = 0
        for plugin in await self.repo.list_enabled():
            try:
                directory = _directory_of(plugin, self.loader)
                result = self.loader.load(directory, settings_override=plugin.settings)
                if result.ok:
                    plugin.status = PluginStatus.ACTIVE.value
                    plugin.last_loaded_at = utcnow()
                    plugin.load_count += 1
                    plugin.load_error = None
                    loaded += 1
                else:
                    plugin.status = PluginStatus.ERROR.value
                    plugin.load_error = result.error
            except Exception as exc:  # noqa: BLE001
                plugin.status = PluginStatus.ERROR.value
                plugin.load_error = str(exc)
                logger.warning("plugin_autoload_failed", plugin=plugin.slug, error=str(exc))

        await self.session.flush()
        if loaded:
            logger.info("plugins_autoloaded", count=loaded)
        return loaded

    # ------------------------------------------------------------- serialise
    def to_dict(self, plugin: Plugin, *, detail: bool = False) -> dict[str, Any]:
        loaded = self.loader.get(plugin.slug)
        data: dict[str, Any] = {
            "id": str(plugin.id),
            "slug": plugin.slug,
            "name": plugin.name,
            "version": plugin.version,
            "description": plugin.description,
            "author": plugin.author,
            "homepage": plugin.homepage,
            "license": plugin.license,
            "icon": plugin.icon,
            "status": plugin.status,
            "enabled": plugin.enabled,
            "capabilities": plugin.capabilities,
            "api_version": plugin.api_version,
            "source": plugin.source,
            "available_version": plugin.available_version,
            "has_update": plugin.has_update,
            "installed_at": plugin.installed_at,
            "last_loaded_at": plugin.last_loaded_at,
            "load_error": plugin.load_error,
            "created_at": plugin.created_at,
        }
        if detail:
            data.update(
                {
                    "manifest": plugin.manifest,
                    "settings": plugin.settings,
                    "install_path": plugin.install_path,
                    "mounted_routes": loaded.routes if loaded else [],
                }
            )
        return data


def _manifest_checksum(manifest: PluginManifest) -> str:
    payload = manifest.model_dump_json().encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _directory_of(plugin: Plugin, loader: PluginLoader) -> str:
    """Recover the plugin's directory name from its recorded install path."""
    from pathlib import Path  # noqa: PLC0415

    path = Path(plugin.install_path)
    try:
        return str(path.relative_to(loader.plugins_dir))
    except ValueError:
        return path.name


def _safe_enum(value: Any, enum_cls: type, default: Any) -> str:
    try:
        return enum_cls(str(value)).value  # type: ignore[no-any-return]
    except (ValueError, TypeError):
        return default.value  # type: ignore[no-any-return]


def now() -> datetime:
    return utcnow()
