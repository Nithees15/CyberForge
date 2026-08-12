# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""AI integration seam.

**No AI feature is implemented in CyberForge v1** — this package contains
interface definitions and a null registry only. See ADR-0018 and the module
docstring in ``interfaces.py`` for what is deliberately absent and why.
"""

from app.services.ai.interfaces import (
    AgentRunner,
    AICapabilityName,
    CompletionRequest,
    CompletionResponse,
    Document,
    DocumentIngestor,
    EmbeddingProvider,
    LLMProvider,
    Message,
    ProviderInfo,
    RAGPipeline,
    SearchResult,
    TranscriptionProvider,
    VectorStore,
    VisionProvider,
)
from app.services.ai.registry import (
    AIRegistry,
    NullAIProvider,
    ai_status,
    get_ai_registry,
    registry,
)

__all__ = [
    "AICapabilityName",
    "AIRegistry",
    "AgentRunner",
    "CompletionRequest",
    "CompletionResponse",
    "Document",
    "DocumentIngestor",
    "EmbeddingProvider",
    "LLMProvider",
    "Message",
    "NullAIProvider",
    "ProviderInfo",
    "RAGPipeline",
    "SearchResult",
    "TranscriptionProvider",
    "VectorStore",
    "VisionProvider",
    "ai_status",
    "get_ai_registry",
    "registry",
]
