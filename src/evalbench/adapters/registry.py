"""Adapter factory resolving model_configs to concrete ModelAdapter instances."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from evalbench.adapters.fake import FakeAdapter
from evalbench.adapters.openai_compat import OpenAICompatibleAdapter
from evalbench.errors import ValidationDomainError

if TYPE_CHECKING:
    import httpx

    from evalbench.adapters.base import ModelAdapter
    from evalbench.storage.assets import AssetStore

SecretResolver = Callable[[str], str | None]


def build_adapter(
    *,
    provider: str,
    model_id: str,
    base_url: str | None,
    api_key_env: str | None,
    asset_store: AssetStore,
    secret_resolver: SecretResolver,
    http_client: httpx.AsyncClient | None = None,
) -> ModelAdapter:
    """Instantiate a ModelAdapter from stored non-secret ModelConfig attributes."""
    if provider == "fake":
        return FakeAdapter()
    if provider in {"openai_compat", "openai", "huggingface", "ollama"}:
        if not base_url:
            raise ValidationDomainError(
                f"Provider {provider!r} requires base_url in model_config params."
            )
        api_key = secret_resolver(api_key_env) if api_key_env else None
        return OpenAICompatibleAdapter(
            base_url=base_url,
            model_id=model_id,
            api_key=api_key,
            asset_store=asset_store,
            http_client=http_client,
        )
    raise ValidationDomainError(f"Unsupported model provider: {provider!r}")
