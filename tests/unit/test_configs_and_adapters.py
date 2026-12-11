"""Unit tests for YAML run configs and OpenAICompatibleAdapter edge cases."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
from scripts.run_benchmark import load_run_config

from evalbench.adapters.base import Message, ModelRequest, TextPart
from evalbench.adapters.errors import (
    AdapterBadRequest,
    AdapterTimeout,
    AdapterUnavailable,
)
from evalbench.adapters.openai_compat import OpenAICompatibleAdapter
from evalbench.storage.assets import LocalAssetStore


@pytest.mark.parametrize(
    "config_path",
    sorted(Path("configs").glob("*.yaml")),
    ids=lambda p: p.name,
)
def test_all_committed_run_configs_are_valid(config_path: Path) -> None:
    cfg = load_run_config(config_path)
    assert cfg.benchmark_path
    assert cfg.model.name
    assert cfg.model.model_id
    if cfg.model.provider == "openai_compat":
        assert cfg.model.base_url is not None
        assert cfg.model.api_key_env is not None
        assert cfg.model.api_key_env.isupper()


@respx.mock
@pytest.mark.parametrize(
    ("status_code", "expected_exc"),
    [
        (401, AdapterBadRequest),
        (403, AdapterBadRequest),
        (422, AdapterBadRequest),
        (500, AdapterUnavailable),
        (502, AdapterUnavailable),
    ],
)
async def test_openai_compat_additional_http_error_mappings(
    tmp_path: Path, status_code: int, expected_exc: type[Exception]
) -> None:
    store = LocalAssetStore(tmp_path / "assets")
    respx.post("https://api.example.test/v1/chat/completions").mock(
        return_value=httpx.Response(status_code, json={"error": "status"})
    )
    adapter = OpenAICompatibleAdapter(
        base_url="https://api.example.test/v1",
        model_id="m1",
        api_key="sk-test",
        asset_store=store,
    )
    req = ModelRequest(messages=(Message(role="user", parts=(TextPart(text="hi"),)),))
    with pytest.raises(expected_exc):
        await adapter.generate(req, timeout_s=2.0)


@respx.mock
async def test_openai_compat_malformed_and_empty_choices_raise_unavailable(tmp_path: Path) -> None:
    store = LocalAssetStore(tmp_path / "assets")
    adapter = OpenAICompatibleAdapter(
        base_url="https://api.example.test/v1",
        model_id="m1",
        api_key=None,
        asset_store=store,
    )
    req = ModelRequest(messages=(Message(role="user", parts=(TextPart(text="hi"),)),))

    respx.post("https://api.example.test/v1/chat/completions").mock(
        return_value=httpx.Response(200, json=["not-an-object"])
    )
    with pytest.raises(AdapterUnavailable, match="non-object"):
        await adapter.generate(req, timeout_s=2.0)

    respx.post("https://api.example.test/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={"choices": []})
    )
    with pytest.raises(AdapterUnavailable, match="empty choices"):
        await adapter.generate(req, timeout_s=2.0)


@respx.mock
async def test_openai_compat_connect_timeout_and_transport_error(tmp_path: Path) -> None:
    store = LocalAssetStore(tmp_path / "assets")
    adapter = OpenAICompatibleAdapter(
        base_url="https://api.example.test/v1",
        model_id="m1",
        api_key=None,
        asset_store=store,
    )
    req = ModelRequest(messages=(Message(role="user", parts=(TextPart(text="hi"),)),))

    respx.post("https://api.example.test/v1/chat/completions").mock(
        side_effect=httpx.ConnectTimeout("connect timed out")
    )
    with pytest.raises(AdapterTimeout):
        await adapter.generate(req, timeout_s=2.0)

    respx.post("https://api.example.test/v1/chat/completions").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    with pytest.raises(AdapterUnavailable, match="ConnectError"):
        await adapter.generate(req, timeout_s=2.0)
