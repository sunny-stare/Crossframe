"""Unit tests for health endpoints, service, and repository."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.exc import OperationalError

from evalbench import __version__
from evalbench.api.app import create_app
from evalbench.api.deps import get_database_manager, get_health_service
from evalbench.api.errors import PROBLEM_MEDIA_TYPE
from evalbench.config import Settings
from evalbench.db.base import Base
from evalbench.errors import DatabaseUnavailableError
from evalbench.repositories.health import HealthRepository
from evalbench.services.health import HealthService

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class _FakeProbe:
    def __init__(self, *, healthy: bool) -> None:
        self._healthy = healthy
        self.called = False

    async def ping(self) -> None:
        self.called = True
        if not self._healthy:
            raise DatabaseUnavailableError("Database readiness check failed.")


class _FakeSession:
    def __init__(self, *, fail: bool) -> None:
        self._fail = fail
        self.executed = False

    async def execute(self, _stmt: object) -> None:
        self.executed = True
        if self._fail:
            raise OperationalError("SELECT 1", {}, OSError("conn refused"))


class _FakeDbManager:
    def __init__(self, *, fail: bool) -> None:
        self.session_obj = _FakeSession(fail=fail)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[_FakeSession]:
        yield self.session_obj


def _make_app(*, healthy: bool) -> tuple[httpx.AsyncClient, _FakeProbe]:
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://app:app@localhost:5432/app"),
        _env_file=None,
    )
    app = create_app(settings=settings)
    probe = _FakeProbe(healthy=healthy)
    app.dependency_overrides[get_health_service] = lambda: HealthService(
        version=__version__,
        probe=probe,
    )
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://test")
    return client, probe


async def test_health_live_succeeds_without_db_probe() -> None:
    client, probe = _make_app(healthy=False)
    async with client:
        resp = await client.get("/api/v1/health/live")

    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "service": "evalbench",
        "version": __version__,
        "database": "not_checked",
    }
    assert probe.called is False


async def test_health_ready_returns_200_when_db_healthy() -> None:
    client, probe = _make_app(healthy=True)
    async with client:
        resp = await client.get("/api/v1/health/ready")

    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "service": "evalbench",
        "version": __version__,
        "database": "ok",
    }
    assert probe.called is True


async def test_health_ready_returns_503_problem_json_when_db_down() -> None:
    client, probe = _make_app(healthy=False)
    async with client:
        resp = await client.get("/api/v1/health/ready")

    assert resp.status_code == 503
    assert resp.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert resp.json()["type"] == "https://evalbench.local/errors/database_unavailable"
    assert probe.called is True


async def test_health_repository_ping_success_and_error() -> None:
    ok_db = _FakeDbManager(fail=False)
    repo_ok = HealthRepository(ok_db)  # type: ignore[arg-type]  # lightweight in-memory session manager fake
    await repo_ok.ping()
    assert ok_db.session_obj.executed is True

    bad_db = _FakeDbManager(fail=True)
    repo_bad = HealthRepository(bad_db)  # type: ignore[arg-type]  # lightweight in-memory session manager fake
    with pytest.raises(DatabaseUnavailableError, match="readiness check failed"):
        await repo_bad.ping()


async def test_lifespan_wires_database_manager_and_deps() -> None:
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://app:app@localhost:5432/app"),
        _env_file=None,
    )
    app = create_app(settings=settings)
    assert {
        "benchmarks",
        "benchmark_versions",
        "test_cases",
        "test_case_assets",
        "rubric_dimensions",
    }.issubset(Base.metadata.tables.keys())

    async with app.router.lifespan_context(app):
        assert hasattr(app.state, "db")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            live = await client.get("/api/v1/health/live")
            assert live.status_code == 200
        assert get_database_manager is not None
        assert get_health_service is not None
