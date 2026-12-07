"""Integration tests for scoring idempotency and SQL cross-check on /summary."""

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
async def test_scoring_idempotency_and_summary_sql_crosscheck(tmp_path: Path) -> None:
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
                mc_id = (
                    await client.post(
                        "/api/v1/model-configs",
                        json={"name": "fake-s", "provider": "fake", "model_id": "fake-1"},
                    )
                ).json()["id"]
                run_id = (
                    await client.post(
                        "/api/v1/runs",
                        json={"benchmark_version_id": bv_id, "model_config_id": mc_id},
                    )
                ).json()["id"]
                await run_svc.wait_for_run(UUID(run_id))

                score1 = await client.post(f"/api/v1/runs/{run_id}/score")
                assert score1.status_code == 200
                score2 = await client.post(f"/api/v1/runs/{run_id}/score")
                assert score2.status_code == 200
                assert score1.json()["evaluations_written"] == score2.json()["evaluations_written"]

                summary = (await client.get(f"/api/v1/runs/{run_id}/summary")).json()

        async with db.session() as session:
            sql_eval_count = (
                await session.execute(
                    text(
                        "SELECT COUNT(*) FROM evaluations e "
                        "JOIN run_results rr ON rr.id = e.run_result_id "
                        "WHERE rr.run_id = :rid"
                    ),
                    {"rid": run_id},
                )
            ).scalar_one()
            assert int(sql_eval_count) == score1.json()["evaluations_written"]

            sql_p50 = (
                await session.execute(
                    text(
                        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) "
                        "FROM run_results WHERE run_id = :rid AND status = 'ok'"
                    ),
                    {"rid": run_id},
                )
            ).scalar_one()
            assert summary["latency"]["p50_ms"] == float(sql_p50)
        await db.dispose()
