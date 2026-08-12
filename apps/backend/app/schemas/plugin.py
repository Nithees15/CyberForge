# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Plugin manifest, registry and marketplace schemas.

The manifest schema is the plugin contract. It is versioned via ``api_version``
so a future breaking change can be detected and reported as INCOMPATIBLE rather
than crashing the loader (ADR-0013).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from pydantic import Field, field_validator, model_validator

from app.models.enums import PluginCapability, PluginStatus
from app.schemas.common import SchemaBase, StrictSchemaBase

#: Plugin API version implemented by this build.
PLUGIN_API_VERSION = "1.0"

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+([-+].+)?$")
_MODULE_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)*$")


class PluginRouteSpec(StrictSchemaBase):
    """A backend router contributed by a plugin.

    ``mount_path`` is relative; the loader always mounts it beneath
    ``/api/v1/plugins/{slug}`` so a plugin cannot shadow a core route.
    """

    mount_path: str = Field(default="", max_length=120)
    router_attribute: str = Field(
        default="router", description="Attribute name of the APIRouter inside the module."
    )
    tags: list[str] = Field(default_factory=list)

    @field_validator("mount_path")
    @classmethod
    def _relative_path(cls, value: str) -> str:
        cleaned = value.strip().strip("/")
        if ".." in cleaned:
            raise ValueError("mount_path must not contain '..'")
        return f"/{cleaned}" if cleaned else ""


class PluginWidgetSpec(StrictSchemaBase):
    """A dashboard widget contributed by a plugin's frontend bundle."""

    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=120)
    component: str = Field(min_length=1, max_length=200)
    default_size: str = Field(default="medium", pattern="^(small|medium|large|full)$")
    description: str | None = Field(default=None, max_length=300)


class PluginPageSpec(StrictSchemaBase):
    path: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=120)
    component: str = Field(min_length=1, max_length=200)
    icon: str | None = Field(default=None, max_length=64)
    nav_section: str = Field(default="plugins", max_length=48)
    required_permission: str | None = Field(default=None, max_length=64)

    @field_validator("path")
    @classmethod
    def _relative_path(cls, value: str) -> str:
        cleaned = value.strip().strip("/")
        if not cleaned or ".." in cleaned:
            raise ValueError("Page path must be a non-empty relative path without '..'")
        return cleaned


class PluginThemeSpec(StrictSchemaBase):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    mode: str = Field(default="dark", pattern="^(dark|light)$")
    #: CSS custom-property overrides applied to the design-token layer (ADR-0015).
    tokens: dict[str, str] = Field(default_factory=dict)


class PluginManifest(StrictSchemaBase):
    """Contents of ``cyberforge.plugin.json``."""

    slug: str = Field(min_length=3, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(default="0.1.0", max_length=32)
    api_version: str = Field(default=PLUGIN_API_VERSION, max_length=16)
    description: str | None = Field(default=None, max_length=2000)
    author: str | None = Field(default=None, max_length=160)
    homepage: str | None = Field(default=None, max_length=500)
    license: str | None = Field(default=None, max_length=64)
    icon: str | None = Field(default=None, max_length=64)

    capabilities: list[PluginCapability] = Field(default_factory=list)

    #: Dotted module path relative to the plugin directory, e.g. ``"backend"``.
    backend_module: str | None = Field(default=None, max_length=200)
    routes: PluginRouteSpec | None = None
    pages: list[PluginPageSpec] = Field(default_factory=list)
    widgets: list[PluginWidgetSpec] = Field(default_factory=list)
    themes: list[PluginThemeSpec] = Field(default_factory=list)
    #: Lab template specs contributed by this plugin.
    lab_templates: list[dict[str, Any]] = Field(default_factory=list)

    #: Declared settings, rendered as a form in the plugin detail page.
    settings_schema: dict[str, Any] = Field(default_factory=dict)
    default_settings: dict[str, Any] = Field(default_factory=dict)

    #: Minimum CyberForge version this plugin supports.
    requires_cyberforge: str | None = Field(default=None, max_length=32)

    @field_validator("slug")
    @classmethod
    def _check_slug(cls, value: str) -> str:
        candidate = value.strip().lower()
        if not _SLUG_RE.match(candidate):
            raise ValueError(
                "Plugin slug must be lowercase alphanumeric with hyphens, 3–64 characters"
            )
        return candidate

    @field_validator("version")
    @classmethod
    def _check_version(cls, value: str) -> str:
        if not _SEMVER_RE.match(value):
            raise ValueError(f"Plugin version '{value}' is not valid semver (e.g. 1.0.0)")
        return value

    @field_validator("backend_module")
    @classmethod
    def _check_module(cls, value: str | None) -> str | None:
        if value is None:
            return None
        candidate = value.strip()
        if not _MODULE_RE.match(candidate):
            raise ValueError(
                "backend_module must be a dotted Python module path relative to the plugin directory"
            )
        return candidate

    @model_validator(mode="after")
    def _capabilities_match_declarations(self) -> PluginManifest:
        """A declared capability must be backed by an actual declaration.

        Catches the common authoring mistake of listing ``routes`` in
        ``capabilities`` but forgetting the ``routes`` block, which would
        otherwise fail silently at load time.
        """
        declared = set(self.capabilities)
        problems: list[str] = []
        if PluginCapability.ROUTES in declared and self.routes is None:
            problems.append("declares 'routes' but has no 'routes' block")
        if PluginCapability.BACKEND_MODULE in declared and not self.backend_module:
            problems.append("declares 'backend_module' but does not set one")
        if PluginCapability.FRONTEND_PAGE in declared and not self.pages:
            problems.append("declares 'frontend_page' but lists no pages")
        if PluginCapability.WIDGET in declared and not self.widgets:
            problems.append("declares 'widget' but lists no widgets")
        if PluginCapability.THEME in declared and not self.themes:
            problems.append("declares 'theme' but lists no themes")
        if PluginCapability.LAB_TEMPLATE in declared and not self.lab_templates:
            problems.append("declares 'lab_template' but lists no templates")
        if self.routes is not None and not self.backend_module:
            problems.append("defines routes but no backend_module to load them from")
        if problems:
            raise ValueError("Manifest inconsistency: " + "; ".join(problems))
        return self


class PluginResponse(SchemaBase):
    id: str
    slug: str
    name: str
    version: str
    description: str | None = None
    author: str | None = None
    homepage: str | None = None
    license: str | None = None
    icon: str | None = None
    status: PluginStatus
    enabled: bool
    capabilities: list[str] = Field(default_factory=list)
    api_version: str
    source: str
    available_version: str | None = None
    has_update: bool = False
    installed_at: datetime | None = None
    last_loaded_at: datetime | None = None
    load_error: str | None = None
    created_at: datetime


class PluginDetailResponse(PluginResponse):
    manifest: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)
    install_path: str
    #: Routes actually mounted for this plugin in the running process.
    mounted_routes: list[str] = Field(default_factory=list)


class PluginSettingsUpdate(StrictSchemaBase):
    settings: dict[str, Any]


class PluginToggleRequest(StrictSchemaBase):
    enabled: bool


class PluginInstallRequest(StrictSchemaBase):
    """Install from a directory already present under ``PLUGINS_DIR``.

    There is no remote repository in v1 (ADR-0013) — the marketplace installs
    from local directories or uploaded archives only.
    """

    directory: str = Field(
        min_length=1, max_length=200, description="Directory name inside the plugins folder."
    )
    enable: bool = Field(default=False, description="Load immediately after installing.")

    @field_validator("directory")
    @classmethod
    def _safe_directory(cls, value: str) -> str:
        """Accept exactly one path segment.

        Absolute paths are rejected rather than silently stripped: `/etc` and
        `etc` mean very different things to a caller, and quietly rewriting one
        into the other would hide the mistake instead of reporting it.
        """
        candidate = value.strip()
        if not candidate:
            raise ValueError("Directory must not be empty")
        if candidate.startswith(("/", "\\")) or (len(candidate) > 1 and candidate[1] == ":"):
            raise ValueError(
                "Directory must be relative to the plugins folder, not an absolute path"
            )
        if ".." in candidate or "/" in candidate or "\\" in candidate:
            raise ValueError("Directory must be a single path segment inside the plugins folder")
        return candidate


class PluginDiscoveryEntry(SchemaBase):
    """A plugin directory found on disk, whether or not it is installed."""

    directory: str
    slug: str | None = None
    name: str | None = None
    version: str | None = None
    description: str | None = None
    installed: bool = False
    valid: bool = True
    error: str | None = None


class PluginDiscoveryResponse(SchemaBase):
    plugins_dir: str
    entries: list[PluginDiscoveryEntry] = Field(default_factory=list)
    scanned_at: datetime


class MarketplaceEntry(SchemaBase):
    """A marketplace listing.

    v1 sources these from the local filesystem only; ``source`` records where an
    entry came from so a future remote catalogue is distinguishable.
    """

    slug: str
    name: str
    version: str
    description: str | None = None
    author: str | None = None
    icon: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    installed: bool = False
    installed_version: str | None = None
    update_available: bool = False
    source: str = "local"
    tags: list[str] = Field(default_factory=list)


class MarketplaceResponse(SchemaBase):
    entries: list[MarketplaceEntry] = Field(default_factory=list)
    total: int = 0
    source: str = Field(
        default="local",
        description="Always 'local' in v1 — no remote repository is contacted.",
    )
    remote_enabled: bool = False
    generated_at: datetime


# The manifest specs are *inputs* and therefore strict. What the runtime reports
# back is a spec plus the slug of the plugin that contributed it, so the frontend
# can attribute a widget or page to its source. These response types add that
# field rather than loosening the input schemas.


class ContributedWidget(PluginWidgetSpec):
    plugin: str = Field(description="Slug of the plugin that contributed this widget.")


class ContributedPage(PluginPageSpec):
    plugin: str = Field(description="Slug of the plugin that contributed this page.")


class ContributedTheme(PluginThemeSpec):
    plugin: str = Field(description="Slug of the plugin that contributed this theme.")


class PluginRuntimeInfo(SchemaBase):
    """What the loader currently has live in-process."""

    api_version: str
    loaded: list[str] = Field(default_factory=list)
    failed: dict[str, str] = Field(default_factory=dict)
    mounted_routes: dict[str, list[str]] = Field(default_factory=dict)
    widgets: list[ContributedWidget] = Field(default_factory=list)
    pages: list[ContributedPage] = Field(default_factory=list)
    themes: list[ContributedTheme] = Field(default_factory=list)
