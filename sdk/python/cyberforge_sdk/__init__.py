# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""CyberForge Plugin SDK (Python).

Import surface for plugin authors. A plugin's backend module imports from here
rather than from ``app.*`` — that indirection is what lets the platform refactor
internals without breaking installed plugins.

Minimal plugin::

    # plugins/my-plugin/backend.py
    from cyberforge_sdk import PluginContext, router

    api = router()

    @api.get("/ping")
    async def ping() -> dict[str, str]:
        return {"pong": "true"}

    def register(ctx: PluginContext) -> None:
        ctx.register_router(api)
        ctx.logger.info("my-plugin ready", version=ctx.manifest.version)

Paired with ``plugins/my-plugin/cyberforge.plugin.json``::

    {
      "slug": "my-plugin",
      "name": "My Plugin",
      "version": "1.0.0",
      "api_version": "1.0",
      "capabilities": ["backend_module", "routes"],
      "backend_module": "backend",
      "routes": { "mount_path": "" }
    }

The router is mounted at ``/api/v1/plugins/my-plugin``.
"""

from cyberforge_sdk.context import PluginContext
from cyberforge_sdk.deps import (
    CurrentUser,
    DbSession,
    OptionalUser,
    Pagination,
    require_permission,
)
from cyberforge_sdk.errors import (
    BadRequest,
    Conflict,
    NotFound,
    PermissionDenied,
    PluginError,
)
from cyberforge_sdk.types import (
    LabTemplateSpec,
    PageSpec,
    Permission,
    PluginCapability,
    Role,
    ThemeSpec,
    WidgetSpec,
)
from cyberforge_sdk.utils import get_logger, router

__version__ = "1.0.0"

#: Plugin API version this SDK targets. A plugin manifest declaring a different
#: major version is refused by the loader rather than loaded and hoped for.
PLUGIN_API_VERSION = "1.0"

__all__ = [
    "PLUGIN_API_VERSION",
    "BadRequest",
    "Conflict",
    "CurrentUser",
    "DbSession",
    "LabTemplateSpec",
    "NotFound",
    "OptionalUser",
    "PageSpec",
    "Pagination",
    "Permission",
    "PermissionDenied",
    "PluginCapability",
    "PluginContext",
    "PluginError",
    "Role",
    "ThemeSpec",
    "WidgetSpec",
    "__version__",
    "get_logger",
    "require_permission",
    "router",
]
