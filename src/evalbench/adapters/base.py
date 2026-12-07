"""Model-agnostic adapter protocol and immutable request/response schemas."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, JsonValue


class TextPart(BaseModel):
    """Plain text content part inside a model message."""

    model_config = ConfigDict(frozen=True)

    type: Literal["text"] = "text"
    text: str


class ImagePart(BaseModel):
    """Image content part referencing an AssetStore URI and MIME type."""

    model_config = ConfigDict(frozen=True)

    type: Literal["image"] = "image"
    asset_ref: str
    mime_type: str


MessagePart = TextPart | ImagePart


class Message(BaseModel):
    """Single chat message passed to a model adapter."""

    model_config = ConfigDict(frozen=True)

    role: Literal["system", "user", "assistant"]
    parts: tuple[MessagePart, ...]


class GenerationParams(BaseModel):
    """Reproducible generation hyperparameters."""

    model_config = ConfigDict(frozen=True)

    temperature: float = 0.0
    max_tokens: int = 512
    seed: int | None = 1234
    top_p: float | None = None


class ModelRequest(BaseModel):
    """Model-agnostic inference request."""

    model_config = ConfigDict(frozen=True)

    messages: tuple[Message, ...]
    params: GenerationParams = GenerationParams()


class ModelResponse(BaseModel):
    """Normalized model inference output."""

    model_config = ConfigDict(frozen=True)

    text: str
    raw: dict[str, JsonValue]
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str | None = None


class ModelAdapter(Protocol):
    """Port implemented by all model provider adapters."""

    name: str
    version: str

    async def generate(self, request: ModelRequest, *, timeout_s: float) -> ModelResponse:
        """Execute one inference call, raising only typed AdapterError subclasses."""
