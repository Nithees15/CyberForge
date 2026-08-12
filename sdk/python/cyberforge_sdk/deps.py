# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""FastAPI dependencies available to plugin routes.

Plugin endpoints authenticate and authorise exactly like core endpoints — the
same dependencies, the same RBAC, the same audit trail. A plugin cannot opt out
of authentication by accident, because there is no unauthenticated shortcut
exported here.

Usage::

    from cyberforge_sdk import CurrentUser, DbSession, require_permission, router
    from cyberforge_sdk import Permission
    from fastapi import Depends

    api = router()

    @api.get("/labs-count")
    async def labs_count(
        session: DbSession,
        user: CurrentUser,
        _: Annotated[object, Depends(require_permission(Permission.LAB_READ))],
    ) -> dict[str, int]:
        ...
"""

from __future__ import annotations

from app.api.deps import (
    CurrentUser,
    DbSession,
    OptionalUser,
    Pagination,
    RequestCtx,
    SettingsDep,
)
from app.api.deps import require as require_permission

__all__ = [
    "CurrentUser",
    "DbSession",
    "OptionalUser",
    "Pagination",
    "RequestCtx",
    "SettingsDep",
    "require_permission",
]
