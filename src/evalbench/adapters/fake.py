"""Deterministic fake model adapter for unit and end-to-end tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

from evalbench.adapters.base import ImagePart, ModelRequest, ModelResponse, TextPart
from evalbench.adapters.errors import AdapterError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic import JsonValue

ScriptedOutcome = ModelResponse | AdapterError | Exception


class FakeAdapter:
    """Deterministic in-memory ModelAdapter with scriptable responses and failures."""

    name = "fake"
    version = "1.0.0"

    def __init__(
        self,
        *,
        responses: dict[str, str] | None = None,
        outcomes: list[ScriptedOutcome] | None = None,
        latency_s: float = 0.0,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._responses = responses or {}
        self._outcomes = list(outcomes) if outcomes else []
        self._latency_s = latency_s
        self._sleep_fn = sleep_fn
        self.calls: list[ModelRequest] = []

    async def generate(self, request: ModelRequest, *, timeout_s: float) -> ModelResponse:
        """Return scripted response or raise scripted AdapterError deterministically."""
        self.calls.append(request)
        if self._latency_s > 0 and self._sleep_fn is not None:
            await self._sleep_fn(min(self._latency_s, timeout_s))

        if self._outcomes:
            outcome = self._outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        prompt_parts = [
            part.text
            for msg in request.messages
            for part in msg.parts
            if isinstance(part, TextPart)
        ]
        image_count = sum(
            1 for msg in request.messages for part in msg.parts if isinstance(part, ImagePart)
        )
        prompt = "\n".join(prompt_parts)
        text = self._responses.get(
            prompt,
            f"[fake:{request.params.seed}] images={image_count} answer={prompt[:48]}",
        )
        raw: dict[str, JsonValue] = {
            "provider": "fake",
            "seed": request.params.seed,
            "image_count": image_count,
        }
        return ModelResponse(
            text=text,
            raw=raw,
            input_tokens=max(1, len(prompt.split()) + image_count * 64),
            output_tokens=max(1, len(text.split())),
            finish_reason="stop",
        )
