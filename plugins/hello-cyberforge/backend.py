# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Reference plugin backend.

Demonstrates the whole backend extension surface:

* an ``APIRouter`` mounted at ``/api/v1/plugins/hello-cyberforge``
* authenticated and permission-gated endpoints using the standard dependencies
* reading plugin settings from the context
* structured logging that inherits the request id

Everything a core endpoint gets, a plugin endpoint gets: RBAC, rate limiting,
CSRF, the audit trail and RFC 9457 error shaping. There is no unauthenticated
back door — the SDK does not export one.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends

from cyberforge_sdk import (
    CurrentUser,
    DbSession,
    NotFound,
    Permission,
    PluginContext,
    require_permission,
    router,
)

api = router()

#: Populated by :func:`register`. Module-level because FastAPI resolves the
#: route functions long after ``register()`` has returned.
_settings: dict[str, Any] = {}
_log = None


@api.get(
    "/hello",
    summary="Greeting",
    description="Returns the configured greeting. Requires authentication like any core route.",
)
async def hello(user: CurrentUser) -> dict[str, Any]:
    return {
        "message": _settings.get("greeting", "Hello from the CyberForge plugin system"),
        "greeted": user.display_name,
        "plugin": "hello-cyberforge",
        "timestamp": datetime.now(UTC),
    }


@api.get(
    "/stats",
    summary="Lab statistics",
    description=(
        "Counts labs by status using the host's repository layer. Demonstrates that a plugin "
        "reads data through the same abstractions the core uses, and is subject to the same "
        "`lab:read` permission."
    ),
)
async def stats(
    session: DbSession,
    user: CurrentUser,
    _: Annotated[object, Depends(require_permission(Permission.LAB_READ))],
) -> dict[str, Any]:
    from app.repositories.lab import LabRepository  # imported lazily: plugin-local

    repo = LabRepository(session)
    counts = await repo.count_by_status()
    return {
        "total": sum(counts.values()),
        "by_status": counts,
        "generated_at": datetime.now(UTC),
    }


@api.get(
    "/settings",
    summary="Effective plugin settings",
    description="Shows the settings the plugin resolved at load time.",
)
async def settings(
    user: CurrentUser,
    _: Annotated[object, Depends(require_permission(Permission.PLUGIN_READ))],
) -> dict[str, Any]:
    return {"settings": _settings}


@api.get(
    "/echo/{value}",
    summary="Echo a value",
    description="Demonstrates path parameters and the shared error contract.",
)
async def echo(value: str, user: CurrentUser) -> dict[str, str]:
    if value == "missing":
        # Raising an SDK error yields the same problem+json shape a core
        # endpoint produces — plugin errors are not a separate dialect.
        raise NotFound("Echo value", value)
    return {"echo": value}


def register(ctx: PluginContext) -> None:
    """Entry point called by the loader when the plugin is enabled."""
    global _settings, _log  # noqa: PLW0603 — module-level plugin state
    _settings = dict(ctx.settings)
    _log = ctx.logger

    ctx.register_router(api)

    # Widgets, pages, themes and templates are also declared in the manifest;
    # registering them here as well keeps the two in sync for hosts that read
    # either source.
    ctx.register_widget(
        id="hello-stats",
        title="Plugin demo",
        component="HelloStatsWidget",
        default_size="medium",
    )
    ctx.register_page(
        path="hello",
        title="Hello Plugin",
        component="HelloPage",
        icon="puzzle",
        nav_section="plugins",
    )

    ctx.logger.info(
        "hello_cyberforge_registered",
        version=ctx.manifest.version,
        routes=len(api.routes),
        greeting=_settings.get("greeting"),
    )
