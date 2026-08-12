# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Plugin registry and marketplace endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status

from app.api.deps import CurrentUser, Pagination, PluginServiceDep, RequestCtx, require
from app.core.permissions import Permission
from app.schemas.common import MessageResponse, PageResponse
from app.schemas.plugin import (
    MarketplaceResponse,
    PluginDetailResponse,
    PluginDiscoveryResponse,
    PluginInstallRequest,
    PluginResponse,
    PluginRuntimeInfo,
    PluginSettingsUpdate,
    PluginToggleRequest,
)

router = APIRouter(prefix="/plugins", tags=["Plugins"])


@router.get(
    "",
    response_model=PageResponse[PluginResponse],
    summary="List installed plugins",
)
async def list_plugins(
    plugins: PluginServiceDep,
    params: Pagination,
    _: Annotated[Any, Depends(require(Permission.PLUGIN_READ))],
    enabled: bool | None = None,
    plugin_status: str | None = None,
) -> PageResponse[PluginResponse]:
    page = await plugins.list_plugins(params, enabled=enabled, status=plugin_status)
    return PageResponse.from_page(
        page, [PluginResponse.model_validate(plugins.to_dict(p)) for p in page.items]
    )


@router.get(
    "/runtime",
    response_model=PluginRuntimeInfo,
    summary="Plugin runtime state",
    description=(
        "What the loader currently has live in this process: loaded slugs, failures, mounted "
        "routes, and the widgets/pages/themes contributed to the frontend."
    ),
)
async def runtime(plugins: PluginServiceDep, user: CurrentUser) -> PluginRuntimeInfo:
    return PluginRuntimeInfo.model_validate(plugins.loader.runtime_info())


@router.get(
    "/discover",
    response_model=PluginDiscoveryResponse,
    summary="Scan the plugins directory",
    description=(
        "Lists every plugin directory on disk, whether installed or not, reporting manifest "
        "validation errors for those that are malformed."
    ),
)
async def discover(
    plugins: PluginServiceDep,
    _: Annotated[Any, Depends(require(Permission.PLUGIN_MANAGE))],
) -> PluginDiscoveryResponse:
    result = plugins.discover()
    installed = {p.slug for p in await plugins.repo.list_all(limit=500)}
    for entry in result["entries"]:
        entry["installed"] = entry["slug"] in installed
    return PluginDiscoveryResponse.model_validate(result)


@router.get(
    "/marketplace",
    response_model=MarketplaceResponse,
    summary="Marketplace listing",
    description=(
        "Available plugins.\n\n"
        "**v1 is local-only** (ADR-0013): entries are sourced from the plugins directory on "
        "disk and **no remote repository is contacted**. `remote_enabled` is always `false`; "
        "the response shape supports a future catalogue without an API change."
    ),
)
async def marketplace(
    plugins: PluginServiceDep,
    _: Annotated[Any, Depends(require(Permission.PLUGIN_READ))],
) -> MarketplaceResponse:
    return MarketplaceResponse.model_validate(await plugins.marketplace())


@router.post(
    "",
    response_model=PluginDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Install a plugin",
    description=(
        "Registers a plugin directory that already exists under the plugins folder. "
        "Installation does **not** load the code — enabling is a separate, explicit step.\n\n"
        "**Plugins are trusted code**: they run in the backend process with its full privileges. "
        "There is no sandbox. The loader enforces path confinement (a plugin path must resolve "
        "inside `CYBERFORGE_PLUGINS_DIR`) but not behavioural isolation."
    ),
)
async def install(
    payload: PluginInstallRequest,
    plugins: PluginServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.PLUGIN_MANAGE))],
) -> PluginDetailResponse:
    plugin = await plugins.install(payload, actor=user, request=request_ctx)
    return PluginDetailResponse.model_validate(plugins.to_dict(plugin, detail=True))


@router.get("/{plugin_id}", response_model=PluginDetailResponse, summary="Get a plugin")
async def get_plugin(
    plugin_id: uuid.UUID,
    plugins: PluginServiceDep,
    _: Annotated[Any, Depends(require(Permission.PLUGIN_READ))],
) -> PluginDetailResponse:
    plugin = await plugins.get(plugin_id)
    return PluginDetailResponse.model_validate(plugins.to_dict(plugin, detail=True))


@router.post(
    "/{plugin_id}/toggle",
    summary="Enable or disable a plugin",
    description=(
        "Enabling loads the plugin into the running process immediately.\n\n"
        "Disabling marks it inactive and drops the loader's handle, but **routes a plugin has "
        "already mounted cannot be removed from a running ASGI app**. When that applies, the "
        "response sets `restart_required: true` rather than implying the endpoints are gone."
    ),
)
async def toggle(
    plugin_id: uuid.UUID,
    payload: PluginToggleRequest,
    plugins: PluginServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.PLUGIN_MANAGE))],
) -> dict[str, Any]:
    plugin = await plugins.get(plugin_id)
    restart_required = False
    if payload.enabled:
        plugin = await plugins.enable(plugin, actor=user, request=request_ctx)
    else:
        plugin, restart_required = await plugins.disable(plugin, actor=user, request=request_ctx)

    return {
        "plugin": plugins.to_dict(plugin, detail=True),
        "restart_required": restart_required,
        "message": (
            "Plugin disabled. Its previously mounted API routes remain reachable until the "
            "backend restarts."
            if restart_required
            else ("Plugin enabled" if payload.enabled else "Plugin disabled")
        ),
    }


@router.put(
    "/{plugin_id}/settings",
    response_model=PluginDetailResponse,
    summary="Update plugin settings",
)
async def update_settings(
    plugin_id: uuid.UUID,
    payload: PluginSettingsUpdate,
    plugins: PluginServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.PLUGIN_MANAGE))],
) -> PluginDetailResponse:
    plugin = await plugins.get(plugin_id)
    updated = await plugins.update_settings(
        plugin, payload.settings, actor=user, request=request_ctx
    )
    return PluginDetailResponse.model_validate(plugins.to_dict(updated, detail=True))


@router.post(
    "/{plugin_id}/check-update",
    response_model=PluginDetailResponse,
    summary="Check for a newer version",
    description=(
        "Re-reads the plugin's manifest from disk. No network request is made — dropping a "
        "newer version of the directory in place is how updates arrive in v1."
    ),
)
async def check_update(
    plugin_id: uuid.UUID,
    plugins: PluginServiceDep,
    _: Annotated[Any, Depends(require(Permission.PLUGIN_MANAGE))],
) -> PluginDetailResponse:
    plugin = await plugins.get(plugin_id)
    checked = await plugins.check_for_update(plugin)
    return PluginDetailResponse.model_validate(plugins.to_dict(checked, detail=True))


@router.post(
    "/{plugin_id}/update",
    response_model=PluginDetailResponse,
    summary="Apply an update",
    description="Re-reads the manifest and reloads the plugin, preserving its enabled state.",
)
async def apply_update(
    plugin_id: uuid.UUID,
    plugins: PluginServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.PLUGIN_MANAGE))],
) -> PluginDetailResponse:
    plugin = await plugins.get(plugin_id)
    updated = await plugins.apply_update(plugin, actor=user, request=request_ctx)
    return PluginDetailResponse.model_validate(plugins.to_dict(updated, detail=True))


@router.delete(
    "/{plugin_id}",
    response_model=MessageResponse,
    summary="Remove a plugin",
    description=(
        "Unregisters the plugin and removes any lab templates it contributed. "
        "**Files on disk are left in place** — deleting a user's files is not something a "
        "registry operation should do silently."
    ),
)
async def remove(
    plugin_id: uuid.UUID,
    plugins: PluginServiceDep,
    request_ctx: RequestCtx,
    user: Annotated[Any, Depends(require(Permission.PLUGIN_MANAGE))],
) -> MessageResponse:
    plugin = await plugins.get(plugin_id)
    await plugins.remove(plugin, actor=user, request=request_ctx)
    return MessageResponse(
        message="Plugin removed from the registry",
        detail="The plugin directory was left on disk and can be reinstalled.",
    )
