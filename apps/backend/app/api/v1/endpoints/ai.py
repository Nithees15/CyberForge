# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""AI capability-discovery endpoint.

**No AI feature is implemented in CyberForge v1** (ADR-0018). This router exists
solely so clients can discover that fact in a structured way and hide AI
affordances rather than render controls that would fail.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import CurrentUser, SettingsDep
from app.schemas.ai import AIStatusResponse
from app.services.ai import ai_status

router = APIRouter(prefix="/ai", tags=["AI (not implemented)"])


@router.get(
    "/status",
    response_model=AIStatusResponse,
    summary="AI capability discovery",
    description=(
        "Reports which AI capabilities are available.\n\n"
        "**In v1 this always returns `enabled: false` with every capability marked "
        "`implemented: false`.** CyberForge ships no LLM client, no embedding model, no vector "
        "store, no RAG pipeline, no agent runtime, and no speech or vision processing. No AI "
        "dependency is installed and no external service is contacted.\n\n"
        "The provider Protocols are defined in `app/services/ai/interfaces.py` so a future "
        "release can register an implementation without changing any existing code path. The "
        "frontend calls this endpoint once at startup and hides AI navigation entirely when "
        "`enabled` is false."
    ),
)
async def status(settings: SettingsDep, user: CurrentUser) -> AIStatusResponse:
    return AIStatusResponse.model_validate(await ai_status(settings))
