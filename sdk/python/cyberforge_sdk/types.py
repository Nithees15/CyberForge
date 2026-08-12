# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Types and enums a plugin needs to describe itself."""

from __future__ import annotations

from app.core.permissions import Permission, Role
from app.models.enums import (
    LabCategory,
    LabDifficulty,
    LabStatus,
    NotificationCategory,
    NotificationLevel,
    PluginCapability,
)
from app.schemas.plugin import (
    PluginManifest,
)
from app.schemas.plugin import (
    PluginPageSpec as PageSpec,
)
from app.schemas.plugin import (
    PluginRouteSpec as RouteSpec,
)
from app.schemas.plugin import (
    PluginThemeSpec as ThemeSpec,
)
from app.schemas.plugin import (
    PluginWidgetSpec as WidgetSpec,
)

#: A lab template contributed by a plugin. The ``spec`` field takes exactly the
#: body ``POST /api/v1/labs`` accepts, so there is one lab format, not two.
LabTemplateSpec = dict[str, object]

__all__ = [
    "LabCategory",
    "LabDifficulty",
    "LabStatus",
    "LabTemplateSpec",
    "NotificationCategory",
    "NotificationLevel",
    "PageSpec",
    "Permission",
    "PluginCapability",
    "PluginManifest",
    "Role",
    "RouteSpec",
    "ThemeSpec",
    "WidgetSpec",
]
