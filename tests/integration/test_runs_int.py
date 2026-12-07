"""Integration tests for model_configs, runs, run_results, and resume against Postgres."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from evalbench.adapters.fake import FakeAdapter
from evalbench.api.app import create_app
from evalbench.api.deps import get_run_service
from evalbench.clock import UtcClock
from evalbench.config import Settings, resolve_env_secret
from evalbench.db.session import DatabaseManager
from evalbench.repositories.run_repo import RunRepository
from evalbench.services.run_service import RunService
from evalbench.storage.assets import LocalAssetStore

_ROOT_DIR = Path(__file__).resolve().parents[2]


@pytest.mark.integration
async def test_runs_end_to_end_against_real_postgres(tmp_path: Path) -> None:
    with PostgresContainer("postgres:16") as pg:
        raw_url = pg.get_connection_url()
        async_url = raw_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
        if async_url.startswith("postgresql://"):
            async_url = async_url.replace("postgresql://", "postgresql+asyncpg://", 1)

        alembic_cfg = Config(str(_ROOT_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(_ROOT_DIR / "migrations"))
        alembic_cfg.set_main_option("sqlalchemy.url", async_url)
        command.upgrade(alembic_cfg, "head")

        settings = Settings(
            database_url=SecretStr(async_url),
            benchmarks_root=_ROOT_DIR / "benchmarks",
            assets_root=tmp_path / "assets",
            _env_file=None,
        )
        app = create_app(settings=settings)
        db = DatabaseManager(async_url)
        run_svc = RunService(
            repo=RunRepository(db),
            asset_store=LocalAssetStore(settings.assets_root),
            clock=UtcClock(),
            secret_resolver=resolve_env_secret,
            adapter_override=FakeAdapter(),
        )
        app.dependency_overrides[get_run_service] = lambda: run_svc

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                imported = await client.post(
                    "/api/v1/benchmarks/import", json={"path": "demo/0.1.0"}
                )
                bv_id = imported.json()["id"]
                await client.post(f"/api/v1/benchmark-versions/{bv_id}/freeze")

                mc = await client.post(
                    "/api/v1/model-configs",
                    json={"name": "fake-int", "provider": "fake", "model_id": "fake-1"},
                )
                assert mc.status_code == 201
                mc_id = mc.json()["id"]

                run_resp = await client.post(
                    "/api/v1/runs",
                    json={"benchmark_version_id": bv_id, "model_config_id": mc_id},
                    headers={"Idempotency-Key": "int-1"},
                )
                assert run_resp.status_code == 202
                run_id = run_resp.json()["id"]

                finished = await run_svc.wait_for_run(UUID(run_id))
                assert finished.completed_cases == 10

                results = await client.get(f"/api/v1/runs/{run_id}/results?limit=20")
                assert results.status_code == 200
                assert len(results.json()["items"]) == 10
        await db.dispose()
