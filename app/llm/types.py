"""Core LLM, embedding, RAG, and handoff types (parity with src/llm/types.ts)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from app.llm.reasoning import ReasoningEffort, ReasoningSetting

if TYPE_CHECKING:
    from app.llm.routing_types import RoutingMeta

ProviderKind = Literal["openai-compatible", "openai", "openai-codex", "gemini"]
SupportLang = Literal["vi", "en"]
ImageMimeType = Literal["image/png", "image/jpeg", "image/webp"]
LLMFinishReason = Literal["stop", "tool_calls", "length", "error"]


class LLMProviderError(Exception):
    """Structured error raised by LLM adapters."""

    def __init__(
        self,
        message: str,
        *,
        provider: ProviderKind,
        model: str,
        status: int | None = None,
        code: str | None = None,
        retriable: bool = True,
        cause: BaseException | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.model = model
        self.status = status
        self.code = code
        self.retriable = retriable
        if cause is not None:
            self.__cause__ = cause


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str | None = None
    thought_signature: str | None = None


@dataclass(slots=True)
class ImageAttachment:
    mime_type: ImageMimeType
    data: str


@dataclass(slots=True)
class LLMMessage:
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    images: list[ImageAttachment] | None = None
    tool_call_id: str | None = None
    tool_name: str | None = None
    tool_calls: list[ToolCall] | None = None


@dataclass(slots=True)
class LLMRequest:
    model: str
    messages: list[LLMMessage]
    max_tokens: int = 2048
    temperature: float = 0.2
    tools: list[ToolDefinition] | None = None
    # None means "auto": an effort that suits the model (see reasoning.py).
    reasoning_effort: ReasoningSetting | None = None
    # What this turn needs; used only where the setting is "auto" and the model is known.
    suggested_effort: ReasoningEffort | None = None
    cache_key: str | None = None
    stream: bool = False
    timeout_ms: int | None = None


@dataclass(slots=True)
class LLMUsage:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0


@dataclass(slots=True)
class LLMStreamChunk:
    type: Literal["text", "tool_call", "usage", "done"]
    delta: str | None = None
    tool_call: ToolCall | None = None
    usage: LLMUsage | None = None
    finish_reason: LLMFinishReason | None = None
    routing_meta: RoutingMeta | None = None


@dataclass(slots=True)
class RetrievedChunk:
    id: str
    source_id: str
    doc_id: str
    lang: str
    category: str
    title: str
    content: str
    score: float
    token_count: int
    sources: dict[str, int] | None = None


@dataclass(slots=True)
class HandoffCard:
    channel: Literal["zalo", "telegram", "email"]
    intent: str
    lang: SupportLang
    title: str
    contact_value: str
    contact_url: str
    summary: str
    copy_text: str
    secondary_channel: dict[str, str] | None = None


@dataclass(slots=True)
class LLMResponse:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: LLMUsage = field(default_factory=LLMUsage)
    finish_reason: LLMFinishReason = "stop"
    provider: ProviderKind = "openai-compatible"
    model: str = ""
    routing_meta: RoutingMeta | None = None


@runtime_checkable
class LLMAdapter(Protocol):
    @property
    def kind(self) -> ProviderKind: ...

    async def complete(self, req: LLMRequest) -> LLMResponse: ...

    def stream(self, req: LLMRequest) -> AsyncIterator[LLMStreamChunk]: ...


@runtime_checkable
class EmbeddingAdapter(Protocol):
    @property
    def provider(self) -> str: ...

    @property
    def model(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    async def embed(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_one(self, text: str) -> list[float]: ...
