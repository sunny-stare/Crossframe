"""Unit tests for DEMO_READ_ONLY enforcement and X-Request-ID middleware."""

from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr

from evalbench.api.app import create_app
from evalbench.api.deps import get_health_service
from evalbench.api.errors import PROBLEM_MEDIA_TYPE
from evalbench.config import Settings
from evalbench.errors import ForbiddenError
from evalbench.services.health import HealthService


class _OkProbe:
    async def ping(self) -> None:
        return None


@pytest.mark.asyncio
async def test_demo_read_only_blocks_mutations_and_sets_request_id() -> None:
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://u:p@localhost:5432/db"),
        demo_read_only=True,
        _env_file=None,
    )
    app = create_app(settings=settings)
    app.dependency_overrides[get_health_service] = lambda: HealthService(
        version="0.1.0", probe=_OkProbe()
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        live = await client.get("/api/v1/health/live", headers={"X-Request-ID": "req-123"})
        assert live.status_code == 200
        assert live.headers["X-Request-ID"] == "req-123"

        for path in (
            "/api/v1/benchmarks/import",
            "/api/v1/runs",
            "/api/v1/reviews",
            "/api/v1/comparisons",
        ):
            resp = await client.post(path, json={})
            assert resp.status_code == 403
            assert resp.headers["content-type"].startswith(PROBLEM_MEDIA_TYPE)
            assert resp.json()["status"] == 403
            assert resp.headers["X-Request-ID"]


def test_forbidden_error_metadata() -> None:
    err = ForbiddenError("blocked")
    assert err.status_code == 403
    assert err.code == "forbidden"
