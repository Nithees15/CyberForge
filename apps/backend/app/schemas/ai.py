# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""AI capability-discovery schemas.

**No AI feature is implemented in this release** (ADR-0018). These schemas exist
so that the surface a future AI layer will expose is already specified, typed
and documented — enabling it later requires writing provider implementations,
not changing any existing contract.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from app.schemas.common import SchemaBase


class AICapability(SchemaBase):
    """One AI capability the platform reserves."""

    name: str
    description: str
    implemented: bool = Field(
        default=False, description="Always false in v1 — no AI provider ships with this release."
    )
    provider: str | None = None
    planned_for: str | None = None


class AIStatusResponse(SchemaBase):
    """``GET /api/v1/ai/status``.

    The frontend calls this once at startup and hides every AI affordance when
    ``enabled`` is false, so no dead UI is presented to the user.
    """

    enabled: bool = False
    provider: str = "null"
    model: str | None = None
    reachable: bool = False
    message: str = (
        "AI features are not implemented in CyberForge v1. "
        "The provider interfaces are defined so they can be added without changing existing code."
    )
    capabilities: list[AICapability] = Field(default_factory=list)
    checked_at: datetime
