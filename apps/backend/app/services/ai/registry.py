# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""AI provider registry and the null implementation.

The registry exists so a future provider can be plugged in with a single
``register_provider(...)`` call. In v1 nothing is registered, so every lookup
returns ``None`` and :func:`ai_status` reports ``enabled=False`` — which the
frontend uses to hide AI affordances entirely rather than show dead controls.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.config import Settings, get_settings
from app.core.errors import AIDisabledError
from app.db.base import utcnow
from app.services.ai.interfaces import (
    AICapabilityName,
    CompletionRequest,
    CompletionResponse,
    ProviderInfo,
)

#: Description shown per capability in ``GET /api/v1/ai/status``.
CAPABILITY_DESCRIPTIONS: dict[AICapabilityName, str] = {
    AICapabilityName.CHAT: "Conversational assistant scoped to your labs and platform state.",
    AICapabilityName.COMPLETION: "Single-shot text generation for summaries and drafts.",
    AICapabilityName.EMBEDDING: "Vector embeddings for semantic search over lab content.",
    AICapabilityName.VECTOR_SEARCH: "Similarity search across indexed documents.",
    AICapabilityName.RAG: "Answers grounded in your own lab notes, reports and documentation.",
    AICapabilityName.AGENT: "Multi-step task execution against the CyberForge API.",
    AICapabilityName.TRANSCRIPTION: "Speech-to-text for voice notes during an engagement.",
    AICapabilityName.VISION: "Screenshot and topology-diagram understanding.",
    AICapabilityName.OCR: "Text extraction from captured images.",
    AICapabilityName.SUMMARIZATION: "Condensed summaries of long logs and reports.",
}


class NullAIProvider:
    """The only provider that ships with v1. It does nothing, deliberately."""

    @property
    def name(self) -> str:
        return "null"

    async def info(self) -> ProviderInfo:
        return ProviderInfo(
            name="null",
            available=False,
            models=[],
            capabilities=[],
            error="AI features are not implemented in CyberForge v1.",
        )

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        raise AIDisabledError()

    async def stream(self, request: CompletionRequest) -> Any:
        raise AIDisabledError()


class AIRegistry:
    """Holds provider implementations by capability.

    Empty in v1. A future release registers an Ollama-backed ``LLMProvider``
    here and everything downstream starts working without further changes.
    """

    def __init__(self) -> None:
        self._providers: dict[AICapabilityName, Any] = {}
        self._null = NullAIProvider()

    def register(self, capability: AICapabilityName, provider: Any) -> None:
        self._providers[capability] = provider

    def unregister(self, capability: AICapabilityName) -> None:
        self._providers.pop(capability, None)

    def get(self, capability: AICapabilityName) -> Any | None:
        return self._providers.get(capability)

    def require(self, capability: AICapabilityName) -> Any:
        provider = self._providers.get(capability)
        if provider is None:
            raise AIDisabledError(
                f"No provider is registered for the '{capability.value}' capability. "
                "AI features are not implemented in this release."
            )
        return provider

    @property
    def null_provider(self) -> NullAIProvider:
        return self._null

    def registered_capabilities(self) -> list[AICapabilityName]:
        return sorted(self._providers, key=lambda c: c.value)

    @property
    def enabled(self) -> bool:
        return bool(self._providers)


registry = AIRegistry()


def get_ai_registry() -> AIRegistry:
    return registry


async def ai_status(settings: Settings | None = None) -> dict[str, Any]:
    """Capability discovery payload for ``GET /api/v1/ai/status``.

    Always reports ``enabled=false`` in v1. The shape is final so enabling AI
    later is a data change, not an API change.
    """
    settings = settings or get_settings()
    registered = set(registry.registered_capabilities())

    return {
        "enabled": registry.enabled and settings.ai_enabled,
        "provider": settings.ai_provider or "null",
        "model": settings.ai_model or None,
        "reachable": False,
        "message": (
            "AI features are not implemented in CyberForge v1. The provider interfaces are "
            "defined in app/services/ai/interfaces.py so they can be added later without "
            "changing any existing code path."
        ),
        "capabilities": [
            _describe_capability(capability, registered) for capability in AICapabilityName
        ],
        "checked_at": _now(),
    }


def _describe_capability(
    capability: AICapabilityName, registered: set[AICapabilityName]
) -> dict[str, Any]:
    provider = registry.get(capability) if capability in registered else None
    return {
        "name": capability.value,
        "description": CAPABILITY_DESCRIPTIONS[capability],
        "implemented": provider is not None,
        "provider": provider.name if provider is not None else None,
        "planned_for": "v2.0",
    }


def _now() -> datetime:
    return utcnow()
