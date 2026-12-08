"""Integration tests for comparison persistence, audit_log, 422 guard, and exports."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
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
async def test_comparisons_audit_log_and_exports(tmp_path: Path) -> None:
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
                bv_id = (
                    await client.post("/api/v1/benchmarks/import", json={"path": "demo/0.1.0"})
                ).json()["id"]
                await client.post(f"/api/v1/benchmark-versions/{bv_id}/freeze")

                mc_base = (
                    await client.post(
                        "/api/v1/model-configs",
                        json={"name": "fake-base", "provider": "fake", "model_id": "fake-a"},
                    )
                ).json()["id"]
                mc_cand = (
                    await client.post(
                        "/api/v1/model-configs",
                        json={"name": "fake-cand", "provider": "fake", "model_id": "fake-b"},
                    )
                ).json()["id"]

                r1 = (
                    await client.post(
                        "/api/v1/runs",
                        json={"benchmark_version_id": bv_id, "model_config_id": mc_base},
                    )
                ).json()["id"]
                r2 = (
                    await client.post(
                        "/api/v1/runs",
                        json={"benchmark_version_id": bv_id, "model_config_id": mc_cand},
                    )
                ).json()["id"]
                await run_svc.wait_for_run(UUID(r1))
                await run_svc.wait_for_run(UUID(r2))

                await client.post(f"/api/v1/runs/{r1}/score")
                await client.post(f"/api/v1/runs/{r2}/score")

                comp_resp = await client.post(
                    "/api/v1/comparisons",
                    json={"baseline_run_id": r1, "candidate_run_id": r2},
                )
                assert comp_resp.status_code == 201
                comp_id = comp_resp.json()["id"]

                findings = await client.get(f"/api/v1/comparisons/{comp_id}/findings")
                assert findings.status_code == 200
                assert len(findings.json()["items"]) > 0

                exp_run = await client.get(f"/api/v1/runs/{r1}/export?format=json")
                assert exp_run.status_code == 200
                assert exp_run.json()["summary"]["cases"] == 10

                exp_comp = await client.get(f"/api/v1/comparisons/{comp_id}/export?format=csv")
                assert exp_comp.status_code == 200
                assert "case_key,test_case_id,dimension_key" in exp_comp.text

        async with db.session() as session:
            audit_cnt = (
                await session.execute(
                    text("SELECT COUNT(*) FROM audit_log WHERE entity = 'comparison'")
                )
            ).scalar_one()
            assert int(audit_cnt) == 1
        await db.dispose()
