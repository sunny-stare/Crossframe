"""OpenAI-compatible multimodal chat completions adapter."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Literal

import anyio
import httpx
from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from evalbench.adapters.base import ImagePart, ModelRequest, ModelResponse, TextPart
from evalbench.adapters.errors import (
    AdapterBadRequest,
    AdapterRateLimited,
    AdapterTimeout,
    AdapterUnavailable,
)

if TYPE_CHECKING:
    from evalbench.storage.assets import AssetStore


class _ChoiceMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: str | None = None
    refusal: str | None = None


class _Choice(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: _ChoiceMessage
    finish_reason: str | None = None


class _Usage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class _ChatCompletionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    choices: list[_Choice]
    usage: _Usage | None = None


class OpenAICompatibleAdapter:
    """Adapter speaking OpenAI `/chat/completions` with base64 data-URL image parts."""

    name = "openai_compat"
    version = "1.0.0"

    def __init__(
        self,
        *,
        base_url: str,
        model_id: str,
        api_key: str | None,
        asset_store: AssetStore,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model_id = model_id
        self._api_key = api_key
        self._asset_store = asset_store
        self._http_client = http_client

    async def generate(self, request: ModelRequest, *, timeout_s: float) -> ModelResponse:
        """Send chat completion request with explicit timeout and typed error mapping."""
        payload = await self._build_payload(request)
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        url = f"{self._base_url}/chat/completions"
        response = await self._post_json(url, payload=payload, headers=headers, timeout_s=timeout_s)
        return self._parse_response(response)

    async def _build_payload(self, request: ModelRequest) -> dict[str, JsonValue]:
        messages_json: list[JsonValue] = []
        for msg in request.messages:
            content_parts: list[JsonValue] = []
            for part in msg.parts:
                if isinstance(part, TextPart):
                    content_parts.append({"type": "text", "text": part.text})
                elif isinstance(part, ImagePart):
                    raw_bytes = await anyio.to_thread.run_sync(
                        self._asset_store.get_bytes, part.asset_ref
                    )
                    encoded = base64.b64encode(raw_bytes).decode("ascii")
                    data_url = f"data:{part.mime_type};base64,{encoded}"
                    content_parts.append({"type": "image_url", "image_url": {"url": data_url}})
            messages_json.append({"role": msg.role, "content": content_parts})

        payload: dict[str, JsonValue] = {
            "model": self._model_id,
            "messages": messages_json,
            "temperature": request.params.temperature,
            "max_tokens": request.params.max_tokens,
        }
        if request.params.seed is not None:
            payload["seed"] = request.params.seed
        if request.params.top_p is not None:
            payload["top_p"] = request.params.top_p
        return payload

    async def _post_json(
        self,
        url: str,
        *,
        payload: dict[str, JsonValue],
        headers: dict[str, str],
        timeout_s: float,
    ) -> httpx.Response:
        try:
            if self._http_client is not None:
                return await self._http_client.post(
                    url, json=payload, headers=headers, timeout=timeout_s
                )
            async with httpx.AsyncClient() as client:
                return await client.post(url, json=payload, headers=headers, timeout=timeout_s)
        except httpx.TimeoutException as exc:
            raise AdapterTimeout(f"Provider call timed out after {timeout_s}s.") from exc
        except httpx.HTTPError as exc:
            raise AdapterUnavailable(f"Provider transport error: {type(exc).__name__}") from exc

    def _parse_response(self, response: httpx.Response) -> ModelResponse:
        status_code = response.status_code
        if status_code == 429:  # noqa: PLR2004
            raise AdapterRateLimited("Provider rate limit exceeded (429).")
        if status_code >= 500:  # noqa: PLR2004
            raise AdapterUnavailable(f"Provider unavailable (HTTP {status_code}).")
        if status_code >= 400:  # noqa: PLR2004
            raise AdapterBadRequest(f"Provider rejected request (HTTP {status_code}).")

        try:
            raw_obj: object = response.json()
            if not isinstance(raw_obj, dict):
                raise AdapterUnavailable("Provider returned non-object JSON payload.")
            raw_dict: dict[str, JsonValue] = {str(k): v for k, v in raw_obj.items()}
            parsed = _ChatCompletionPayload.model_validate(raw_dict)
        except (ValueError, ValidationError) as exc:
            raise AdapterUnavailable(f"Malformed provider response: {exc}") from exc

        if not parsed.choices:
            raise AdapterUnavailable("Provider returned empty choices array.")
        choice = parsed.choices[0]
        text = choice.message.content or choice.message.refusal or ""
        finish_reason: Literal["content_filter"] | str | None = choice.finish_reason
        if choice.message.refusal and not choice.message.content:
            finish_reason = "content_filter"

        return ModelResponse(
            text=text,
            raw=raw_dict,
            input_tokens=parsed.usage.prompt_tokens if parsed.usage else None,
            output_tokens=parsed.usage.completion_tokens if parsed.usage else None,
            finish_reason=finish_reason,
        )
