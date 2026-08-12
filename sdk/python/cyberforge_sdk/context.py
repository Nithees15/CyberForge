# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Plugin context re-export.

The concrete implementation lives in the host application
(``app.plugins.loader.PluginContext``). Re-exporting it here means a plugin
imports ``cyberforge_sdk.PluginContext`` and keeps working if the host moves the
class.
"""

from __future__ import annotations

from app.plugins.loader import PluginContext

__all__ = ["PluginContext"]
