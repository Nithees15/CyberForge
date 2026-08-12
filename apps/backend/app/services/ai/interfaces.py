# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""AI provider interfaces — **specification only, no implementation** (ADR-0018).

CyberForge v1 ships **zero** AI functionality. There is no Ollama client, no LLM
call, no embedding model, no vector store, no RAG pipeline, no agent loop, no
speech or vision processing. Nothing in this package performs I/O, and no AI
dependency appears anywhere in ``pyproject.toml``.

What this module *is*: the set of Protocols a future AI layer will implement.
They exist now so the seam is designed before anything is built against it —
adding Ollama later means writing one class per protocol and registering it, with
no change to any existing call site.

Every protocol method is declared with ``...`` and never called. The concrete
:class:`~app.services.ai.registry.NullAIProvider` reports ``enabled=False``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable


class AICapabilityName(StrEnum):
    """Capabilities the platform reserves for a future AI layer."""

    CHAT = "chat"
    """Conversational assistance about labs, findings and platform usage."""

    COMPLETION = "completion"
    EMBEDDING = "embedding"
    VECTOR_SEARCH = "vector_search"
    RAG = "rag"
    """Retrieval-augmented answers over lab documentation and reports."""

    AGENT = "agent"
    """Multi-step task execution against the CyberForge API."""

    TRANSCRIPTION = "transcription"
    """Speech-to-text for voice notes."""

    VISION = "vision"
    """Screenshot and diagram understanding."""

    OCR = "ocr"
    SUMMARIZATION = "summarization"


@dataclass(slots=True)
class Message:
    """One turn in a conversation."""

    role: str  # system | user | assistant | tool
    content: str
    name: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CompletionRequest:
    messages: Sequence[Message]
    model: str | None = None
    temperature: float = 0.2
    max_tokens: int | None = None
    stop: Sequence[str] | None = None
    stream: bool = False
    tools: Sequence[dict[str, Any]] | None = None


@dataclass(slots=True)
class CompletionResponse:
    content: str
    model: str
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class Document:
    """A chunk of text destined for a vector store."""

    id: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class SearchResult:
    document: Document
    score: float


@dataclass(slots=True)
class ProviderInfo:
    name: str
    available: bool
    models: list[str] = field(default_factory=list)
    capabilities: list[AICapabilityName] = field(default_factory=list)
    error: str | None = None


@runtime_checkable
class LLMProvider(Protocol):
    """Text generation. **Not implemented in v1.**"""

    @property
    def name(self) -> str: ...

    async def info(self) -> ProviderInfo: ...

    async def complete(self, request: CompletionRequest) -> CompletionResponse: ...

    async def stream(self, request: CompletionRequest) -> AsyncIterator[str]: ...


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Text → vector. **Not implemented in v1.**"""

    @property
    def name(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


@runtime_checkable
class VectorStore(Protocol):
    """Vector persistence and similarity search. **Not implemented in v1.**"""

    async def upsert(
        self, collection: str, documents: Sequence[Document], vectors: Sequence[Sequence[float]]
    ) -> None: ...

    async def search(
        self, collection: str, vector: Sequence[float], *, limit: int = 5
    ) -> list[SearchResult]: ...

    async def delete(self, collection: str, ids: Sequence[str]) -> int: ...

    async def collections(self) -> list[str]: ...


@runtime_checkable
class DocumentIngestor(Protocol):
    """Source material → chunked documents. **Not implemented in v1.**"""

    async def ingest(
        self, source: str, *, metadata: dict[str, Any] | None = None
    ) -> list[Document]: ...


@runtime_checkable
class RAGPipeline(Protocol):
    """Retrieval-augmented question answering. **Not implemented in v1.**"""

    async def answer(
        self, question: str, *, collection: str, limit: int = 5
    ) -> CompletionResponse: ...


@runtime_checkable
class AgentRunner(Protocol):
    """Multi-step tool-using agent. **Not implemented in v1.**

    A future implementation would be granted a *scoped* subset of the caller's
    permissions — never more — and every tool invocation would be written to the
    same audit trail as a human action.
    """

    async def run(
        self, objective: str, *, tools: Sequence[str], max_steps: int = 10
    ) -> dict[str, Any]: ...


@runtime_checkable
class TranscriptionProvider(Protocol):
    """Speech → text. **Not implemented in v1.**"""

    async def transcribe(self, audio: bytes, *, language: str | None = None) -> str: ...


@runtime_checkable
class VisionProvider(Protocol):
    """Image understanding and OCR. **Not implemented in v1.**"""

    async def describe(self, image: bytes, *, prompt: str | None = None) -> str: ...

    async def extract_text(self, image: bytes) -> str: ...


__all__ = [
    "AICapabilityName",
    "AgentRunner",
    "CompletionRequest",
    "CompletionResponse",
    "Document",
    "DocumentIngestor",
    "EmbeddingProvider",
    "LLMProvider",
    "Message",
    "ProviderInfo",
    "RAGPipeline",
    "SearchResult",
    "TranscriptionProvider",
    "VectorStore",
    "VisionProvider",
]
