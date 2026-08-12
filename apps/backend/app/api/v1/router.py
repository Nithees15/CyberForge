# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Aggregate v1 API router.

Order matters for a couple of routes: ``/labs/templates`` and ``/labs/stats``
must be registered before ``/labs/{lab_id}`` inside their own module, which they
are. Across modules, prefixes are disjoint.

``auth`` is registered before ``mfa`` and ``sso`` so the fixed ``/auth/...``
paths win over anything that could otherwise be read as a parameter.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin,
    ai,
    auth,
    challenges,
    containers,
    engagements,
    events,
    jobs,
    labs,
    mfa,
    networks,
    plugins,
    reports,
    sso,
    storage,
    system,
    teams,
    terminals,
    users,
    webhooks,
    workbench,
)

api_router = APIRouter()

api_router.include_router(auth.router)
api_router.include_router(mfa.router)
api_router.include_router(sso.router)
api_router.include_router(users.router)
api_router.include_router(teams.router)
api_router.include_router(labs.router)
api_router.include_router(challenges.router)
api_router.include_router(containers.router)
api_router.include_router(networks.router)
api_router.include_router(storage.router)
api_router.include_router(reports.router)
api_router.include_router(engagements.router)
api_router.include_router(plugins.router)
api_router.include_router(webhooks.router)
api_router.include_router(jobs.router)
api_router.include_router(events.router)
api_router.include_router(terminals.router)
api_router.include_router(workbench.router)
api_router.include_router(admin.router)
api_router.include_router(system.router)
api_router.include_router(ai.router)

__all__ = ["api_router"]
