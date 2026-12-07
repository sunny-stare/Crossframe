"""Unit and respx HTTP tests for FakeAdapter, OpenAICompatibleAdapter, and registry."""

from __future__ import annotations

import base64
import json
from typing import TYPE_CHECKING

import httpx
import pytest
import respx

from evalbench.adapters.base import GenerationParams, ImagePart, Message, ModelRequest, TextPart
from evalbench.adapters.errors import (
    AdapterBadRequest,
    AdapterRateLimited,
    AdapterTimeout,
    AdapterUnavailable,
)
from evalbench.adapters.fake import FakeAdapter
from evalbench.adapters.openai_compat import OpenAICompatibleAdapter
from evalbench.adapters.registry import build_adapter
from evalbench.errors import ValidationDomainError
from evalbench.storage.assets import LocalAssetStore

if TYPE_CHECKING:
    from pathlib import Path


@respx.mock
async def test_openai_compat_adapter_builds_base64_image_payload(tmp_path: Path) -> None:
    store = LocalAssetStore(tmp_path / "assets")
    png_bytes = b"\x89PNG\r\n\x1a\nchart-bytes"
    stored = store.put_bytes(png_bytes, extension=".png", mime_type="image/png")

    route = respx.post("https://api.example.test/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Q4 (175M)"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 8},
            },
        )
    )

    adapter = OpenAICompatibleAdapter(
        base_url="https://api.example.test/v1",
        model_id="gpt-4o-mini",
        api_key="sk-test-never-persist",
        asset_store=store,
    )
    req = ModelRequest(
        messages=(
            Message(
                role="user",
                parts=(
                    TextPart(text="Read chart"),
                    ImagePart(asset_ref=stored.uri, mime_type=stored.mime_type),
                ),
            ),
        ),
        params=GenerationParams(temperature=0.0, max_tokens=128, seed=1234, top_p=0.9),
    )

    resp = await adapter.generate(req, timeout_s=5.0)

    assert route.called
    sent_headers = route.calls[0].request.headers
    assert sent_headers["authorization"] == "Bearer sk-test-never-persist"
    sent_body = json.loads(route.calls[0].request.content.decode("utf-8"))
    assert sent_body["model"] == "gpt-4o-mini"
    assert sent_body["seed"] == 1234
    parts = sent_body["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "Read chart"}
    expected_url = f"data:image/png;base64,{base64.b64encode(png_bytes).decode('ascii')}"
    assert parts[1] == {"type": "image_url", "image_url": {"url": expected_url}}

    assert resp.text == "Q4 (175M)"
    assert resp.input_tokens == 120
    assert resp.output_tokens == 8
    assert resp.finish_reason == "stop"


@respx.mock
@pytest.mark.parametrize(
    ("status_code", "expected_exc"),
    [
        (429, AdapterRateLimited),
        (503, AdapterUnavailable),
        (400, AdapterBadRequest),
    ],
)
async def test_openai_compat_maps_http_errors(
    tmp_path: Path, status_code: int, expected_exc: type[Exception]
) -> None:
    store = LocalAssetStore(tmp_path / "assets")
    respx.post("https://api.example.test/v1/chat/completions").mock(
        return_value=httpx.Response(status_code, json={"error": "boom"})
    )
    adapter = OpenAICompatibleAdapter(
        base_url="https://api.example.test/v1",
        model_id="m1",
        api_key=None,
        asset_store=store,
    )
    req = ModelRequest(messages=(Message(role="user", parts=(TextPart(text="hi"),)),))

    with pytest.raises(expected_exc):
        await adapter.generate(req, timeout_s=2.0)


@respx.mock
async def test_openai_compat_maps_timeout_and_refusal(tmp_path: Path) -> None:
    store = LocalAssetStore(tmp_path / "assets")
    respx.post("https://api.example.test/v1/chat/completions").mock(
        side_effect=httpx.ReadTimeout("timed out")
    )
    adapter = OpenAICompatibleAdapter(
        base_url="https://api.example.test/v1",
        model_id="m1",
        api_key=None,
        asset_store=store,
    )
    req = ModelRequest(messages=(Message(role="user", parts=(TextPart(text="hi"),)),))
    with pytest.raises(AdapterTimeout):
        await adapter.generate(req, timeout_s=1.0)

    respx.post("https://api.example.test/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": None, "refusal": "Cannot fabricate figures."},
                        "finish_reason": "stop",
                    }
                ]
            },
        )
    )
    refusal = await adapter.generate(req, timeout_s=1.0)
    assert refusal.finish_reason == "content_filter"
    assert "Cannot fabricate" in refusal.text


async def test_fake_adapter_and_registry(tmp_path: Path) -> None:
    store = LocalAssetStore(tmp_path / "assets")
    fake = build_adapter(
        provider="fake",
        model_id="fake-v1",
        base_url=None,
        api_key_env=None,
        asset_store=store,
        secret_resolver=lambda _k: None,
    )
    assert isinstance(fake, FakeAdapter)

    live = build_adapter(
        provider="openai_compat",
        model_id="Qwen/Qwen2.5-VL-72B-Instruct",
        base_url="https://router.huggingface.co/v1",
        api_key_env="MODEL_B_API_KEY",
        asset_store=store,
        secret_resolver=lambda name: "hf_secret_123" if name == "MODEL_B_API_KEY" else None,
    )
    assert isinstance(live, OpenAICompatibleAdapter)

    with pytest.raises(ValidationDomainError, match="base_url"):
        build_adapter(
            provider="openai_compat",
            model_id="m",
            base_url=None,
            api_key_env=None,
            asset_store=store,
            secret_resolver=lambda _k: None,
        )

    with pytest.raises(ValidationDomainError, match="Unsupported"):
        build_adapter(
            provider="unknown_vendor",
            model_id="m",
            base_url=None,
            api_key_env=None,
            asset_store=store,
            secret_resolver=lambda _k: None,
        )
