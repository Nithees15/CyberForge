# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Plugin discovery, validation and dynamic loading (ADR-0013).

A plugin is a directory under ``CYBERFORGE_PLUGINS_DIR`` containing
``cyberforge.plugin.json``. The loader:

1. **Discovers** — scans the directory, parses and validates each manifest.
2. **Validates** — rejects manifests whose declared capabilities are not backed
   by real declarations, and whose ``api_version`` this build does not implement.
3. **Loads** — imports the declared backend module and calls
   ``register(context)``, then collects any contributed router.

Security posture, stated plainly: **plugins are trusted code**. They run in the
backend process with its full privileges. There is no sandbox, and this module
does not pretend otherwise. What it *does* enforce is path confinement — a
plugin path is resolved and must remain inside ``PLUGINS_DIR``, so a symlink or
``..`` cannot make the loader import code from elsewhere on the filesystem.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from fastapi import APIRouter
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.errors import PluginError
from app.core.logging import get_logger
from app.core.metrics import plugin_loads_total, plugins_loaded
from app.schemas.plugin import PLUGIN_API_VERSION, PluginManifest

logger = get_logger(__name__)

MANIFEST_FILENAME = "cyberforge.plugin.json"

#: Module namespace under which plugin backends are imported, so a plugin
#: module named ``backend`` cannot collide with anything in ``app``.
MODULE_NAMESPACE = "cyberforge_plugins"


@dataclass(slots=True)
class LoadedPlugin:
    """A plugin currently live in the process."""

    slug: str
    manifest: PluginManifest
    path: Path
    module: ModuleType | None = None
    router: APIRouter | None = None
    mount_path: str = ""
    routes: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass(slots=True)
class DiscoveredPlugin:
    """A directory found on disk, valid or not."""

    directory: str
    path: Path
    manifest: PluginManifest | None = None
    error: str | None = None

    @property
    def valid(self) -> bool:
        return self.manifest is not None and self.error is None


class PluginContext:
    """The object handed to a plugin's ``register()`` function.

    This is the plugin API surface. It is deliberately narrow: a plugin can
    contribute a router, register widgets/pages/themes and read its settings.
    It is *not* given the database session or the request — those are obtained
    through normal FastAPI dependencies inside the plugin's own routes, so
    plugin endpoints are authenticated and authorised exactly like core ones.
    """

    def __init__(
        self, slug: str, manifest: PluginManifest, settings: dict[str, Any], path: Path
    ) -> None:
        self.slug = slug
        self.manifest = manifest
        self.settings = settings
        self.path = path
        self.logger = get_logger(f"plugin.{slug}")
        self._router: APIRouter | None = None
        self._widgets: list[dict[str, Any]] = []
        self._pages: list[dict[str, Any]] = []
        self._themes: list[dict[str, Any]] = []
        self._lab_templates: list[dict[str, Any]] = []

    # -- contribution points --------------------------------------------------
    def register_router(self, router: APIRouter) -> None:
        """Contribute an APIRouter, mounted under ``/api/v1/plugins/<slug>``."""
        self._router = router

    def register_widget(self, **widget: Any) -> None:
        self._widgets.append(widget)

    def register_page(self, **page: Any) -> None:
        self._pages.append(page)

    def register_theme(self, **theme: Any) -> None:
        self._themes.append(theme)

    def register_lab_template(self, **template: Any) -> None:
        self._lab_templates.append(template)

    # -- accessors ------------------------------------------------------------
    @property
    def router(self) -> APIRouter | None:
        return self._router

    @property
    def widgets(self) -> list[dict[str, Any]]:
        return self._widgets

    @property
    def pages(self) -> list[dict[str, Any]]:
        return self._pages

    @property
    def themes(self) -> list[dict[str, Any]]:
        return self._themes

    @property
    def lab_templates(self) -> list[dict[str, Any]]:
        return self._lab_templates

    def setting(self, key: str, default: Any = None) -> Any:
        return self.settings.get(key, self.manifest.default_settings.get(key, default))


class PluginLoader:
    """Discovers and loads plugins from the configured directory."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._loaded: dict[str, LoadedPlugin] = {}
        self._failed: dict[str, str] = {}

    # ------------------------------------------------------------- properties
    @property
    def plugins_dir(self) -> Path:
        return self._settings.plugins_path

    @property
    def loaded(self) -> dict[str, LoadedPlugin]:
        return dict(self._loaded)

    @property
    def failed(self) -> dict[str, str]:
        return dict(self._failed)

    def get(self, slug: str) -> LoadedPlugin | None:
        return self._loaded.get(slug)

    # -------------------------------------------------------- path safety --
    def resolve_plugin_path(self, directory: str) -> Path:
        """Resolve a plugin directory, refusing anything outside ``PLUGINS_DIR``.

        ``Path.resolve()`` follows symlinks, so this also blocks a symlinked
        directory pointing at arbitrary code elsewhere on the host.
        """
        root = self.plugins_dir.resolve()
        candidate = (root / directory).resolve()
        if candidate != root and root not in candidate.parents:
            raise PluginError(
                f"Plugin path '{directory}' resolves outside the plugins directory and was rejected.",
                code="plugin_path_escape",
            )
        return candidate

    # ------------------------------------------------------------- discovery
    def read_manifest(self, path: Path) -> PluginManifest:
        """Parse and validate a plugin manifest."""
        manifest_path = path / MANIFEST_FILENAME
        if not manifest_path.is_file():
            raise PluginError(
                f"'{path.name}' has no {MANIFEST_FILENAME}", code="plugin_manifest_missing"
            )

        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise PluginError(
                f"{MANIFEST_FILENAME} in '{path.name}' is not valid JSON: {exc}",
                code="plugin_manifest_invalid",
            ) from exc

        try:
            manifest = PluginManifest.model_validate(raw)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()[:5]
            )
            raise PluginError(
                f"{MANIFEST_FILENAME} in '{path.name}' failed validation: {problems}",
                code="plugin_manifest_invalid",
            ) from exc

        major = manifest.api_version.split(".")[0]
        if major != PLUGIN_API_VERSION.split(".")[0]:
            raise PluginError(
                f"Plugin '{manifest.slug}' targets plugin API {manifest.api_version}, "
                f"but this build implements {PLUGIN_API_VERSION}.",
                code="plugin_incompatible",
            )
        return manifest

    def discover(self) -> list[DiscoveredPlugin]:
        """Scan the plugins directory. Never raises — invalid entries are reported."""
        results: list[DiscoveredPlugin] = []
        root = self.plugins_dir
        if not root.is_dir():
            logger.debug("plugins_dir_missing", path=str(root))
            return results

        for entry in sorted(root.iterdir()):
            if not entry.is_dir() or entry.name.startswith((".", "_")):
                continue
            if not (entry / MANIFEST_FILENAME).is_file():
                continue
            try:
                manifest = self.read_manifest(entry)
                results.append(
                    DiscoveredPlugin(directory=entry.name, path=entry, manifest=manifest)
                )
            except PluginError as exc:
                results.append(DiscoveredPlugin(directory=entry.name, path=entry, error=exc.detail))
        return results

    # ---------------------------------------------------------------- loading
    def _import_module(self, slug: str, path: Path, module_name: str) -> ModuleType:
        """Import a plugin's backend module from its directory.

        The module is registered under a dedicated namespace so plugins cannot
        shadow application modules, and the plugin directory is placed on
        ``sys.path`` only for the duration of the import.
        """
        relative = Path(*module_name.split("."))
        candidates = [path / f"{relative}.py", path / relative / "__init__.py"]
        module_path = next((c for c in candidates if c.is_file()), None)
        if module_path is None:
            raise PluginError(
                f"Plugin '{slug}' declares backend_module '{module_name}' but no such module "
                f"exists in {path.name}/",
                code="plugin_module_missing",
            )

        qualified = f"{MODULE_NAMESPACE}.{slug.replace('-', '_')}.{module_name}"
        spec = importlib.util.spec_from_file_location(qualified, module_path)
        if spec is None or spec.loader is None:
            raise PluginError(f"Could not load module '{module_name}' for plugin '{slug}'")

        module = importlib.util.module_from_spec(spec)
        sys.modules[qualified] = module

        added_path = str(path)
        inserted = added_path not in sys.path
        if inserted:
            sys.path.insert(0, added_path)
        try:
            spec.loader.exec_module(module)
        except Exception as exc:
            sys.modules.pop(qualified, None)
            raise PluginError(
                f"Plugin '{slug}' raised while importing '{module_name}': {exc}",
                code="plugin_import_failed",
            ) from exc
        finally:
            if inserted:
                sys.path.remove(added_path)
        return module

    def load(
        self, directory: str, *, settings_override: dict[str, Any] | None = None
    ) -> LoadedPlugin:
        """Load a single plugin and return its live handle."""
        path = self.resolve_plugin_path(directory)
        manifest = self.read_manifest(path)
        slug = manifest.slug

        if slug in self._loaded:
            return self._loaded[slug]

        loaded = LoadedPlugin(slug=slug, manifest=manifest, path=path)

        try:
            if manifest.backend_module:
                module = self._import_module(slug, path, manifest.backend_module)
                loaded.module = module

                register = getattr(module, "register", None)
                context = PluginContext(
                    slug=slug,
                    manifest=manifest,
                    settings={**manifest.default_settings, **(settings_override or {})},
                    path=path,
                )
                if callable(register):
                    register(context)
                elif manifest.routes is not None:
                    # Fall back to a module-level router attribute.
                    router = getattr(module, manifest.routes.router_attribute, None)
                    if isinstance(router, APIRouter):
                        context.register_router(router)

                if context.router is not None:
                    loaded.router = context.router
                    loaded.mount_path = manifest.routes.mount_path if manifest.routes else ""
                    loaded.routes = [
                        f"{loaded.mount_path}{getattr(route, 'path', '')}"
                        for route in context.router.routes
                    ]
        except PluginError as exc:
            loaded.error = exc.detail
            self._failed[slug] = exc.detail
            plugin_loads_total.labels(result="failure").inc()
            logger.warning("plugin_load_failed", plugin=slug, error=exc.detail)
            return loaded
        except Exception as exc:
            loaded.error = str(exc)
            self._failed[slug] = str(exc)
            plugin_loads_total.labels(result="failure").inc()
            logger.exception("plugin_load_failed", plugin=slug)
            return loaded

        self._loaded[slug] = loaded
        self._failed.pop(slug, None)
        plugin_loads_total.labels(result="success").inc()
        plugins_loaded.set(len(self._loaded))
        logger.info(
            "plugin_loaded", plugin=slug, version=manifest.version, routes=len(loaded.routes)
        )
        return loaded

    def unload(self, slug: str) -> bool:
        """Drop a plugin's handle.

        Note honestly: FastAPI cannot remove a mounted route at runtime, so a
        plugin's routes remain reachable until restart. The plugin is marked
        disabled in the database and skipped on the next boot; the API says so
        in the disable response rather than implying a live unmount.
        """
        loaded = self._loaded.pop(slug, None)
        if loaded is None:
            return False
        prefix = f"{MODULE_NAMESPACE}.{slug.replace('-', '_')}"
        for name in [m for m in sys.modules if m == prefix or m.startswith(f"{prefix}.")]:
            sys.modules.pop(name, None)
        plugins_loaded.set(len(self._loaded))
        logger.info("plugin_unloaded", plugin=slug)
        return True

    def load_all(self, slugs: list[str] | None = None) -> list[LoadedPlugin]:
        """Load every discovered plugin, or just the given slugs."""
        results: list[LoadedPlugin] = []
        for discovered in self.discover():
            if discovered.manifest is None:
                if discovered.error:
                    self._failed[discovered.directory] = discovered.error
                continue
            if slugs is not None and discovered.manifest.slug not in slugs:
                continue
            results.append(self.load(discovered.directory))
        return results

    # ------------------------------------------------------- contributions --
    def collect_contributions(self) -> dict[str, list[dict[str, Any]]]:
        """Aggregate widgets, pages and themes declared by loaded plugins.

        Read from manifests rather than from ``register()`` side effects, so the
        frontend gets a consistent picture even for plugins with no backend
        module at all.
        """
        widgets: list[dict[str, Any]] = []
        pages: list[dict[str, Any]] = []
        themes: list[dict[str, Any]] = []
        templates: list[dict[str, Any]] = []

        for plugin in self._loaded.values():
            manifest = plugin.manifest
            for widget in manifest.widgets:
                widgets.append({**widget.model_dump(), "plugin": manifest.slug})
            for page in manifest.pages:
                pages.append({**page.model_dump(), "plugin": manifest.slug})
            for theme in manifest.themes:
                themes.append({**theme.model_dump(), "plugin": manifest.slug})
            for template in manifest.lab_templates:
                templates.append({**template, "source_plugin": manifest.slug})

        return {"widgets": widgets, "pages": pages, "themes": themes, "lab_templates": templates}

    def runtime_info(self) -> dict[str, Any]:
        contributions = self.collect_contributions()
        return {
            "api_version": PLUGIN_API_VERSION,
            "loaded": sorted(self._loaded),
            "failed": dict(self._failed),
            "mounted_routes": {slug: p.routes for slug, p in self._loaded.items() if p.routes},
            "widgets": contributions["widgets"],
            "pages": contributions["pages"],
            "themes": contributions["themes"],
        }


_loader: PluginLoader | None = None


def get_plugin_loader() -> PluginLoader:
    global _loader  # noqa: PLW0603 — application-scoped singleton
    if _loader is None:
        _loader = PluginLoader()
    return _loader


def set_plugin_loader(loader: PluginLoader | None) -> None:
    """Override the loader — used by tests."""
    global _loader  # noqa: PLW0603
    _loader = loader
