"""Integration tests for human reviews, seeded taxonomy, blind mode, and agreement."""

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
async def test_reviews_taxonomy_atomic_submit_and_agreement(tmp_path: Path) -> None:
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
                tags = (await client.get("/api/v1/error-tags")).json()
                assert len(tags) == 12

                bv_id = (
                    await client.post("/api/v1/benchmarks/import", json={"path": "demo/0.1.0"})
                ).json()["id"]
                await client.post(f"/api/v1/benchmark-versions/{bv_id}/freeze")
                mc_id = (
                    await client.post(
                        "/api/v1/model-configs",
                        json={"name": "fake-rev", "provider": "fake", "model_id": "fake-1"},
                    )
                ).json()["id"]
                run_id = (
                    await client.post(
                        "/api/v1/runs",
                        json={"benchmark_version_id": bv_id, "model_config_id": mc_id},
                    )
                ).json()["id"]
                await run_svc.wait_for_run(UUID(run_id))

                r1 = (
                    await client.post(
                        "/api/v1/reviewers",
                        json={"display_name": "R1", "email": "r1@example.com"},
                    )
                ).json()
                r2 = (
                    await client.post(
                        "/api/v1/reviewers",
                        json={"display_name": "R2", "email": "r2@example.com"},
                    )
                ).json()

                q1 = (
                    await client.get(f"/api/v1/review-queue?reviewer_id={r1['id']}&blind=true")
                ).json()
                assert len(q1) >= 2
                assert q1[0]["model_name"] is None

                for idx, score_pair in enumerate([(4, 4), (1, 2)]):
                    for reviewer, score_val in [(r1, score_pair[0]), (r2, score_pair[1])]:
                        sub = await client.post(
                            "/api/v1/reviews",
                            json={
                                "run_result_id": q1[idx]["run_result_id"],
                                "reviewer_id": reviewer["id"],
                                "blind": True,
                                "scores": [
                                    {"dimension_key": "task_correctness", "score": score_val}
                                ],
                                "severity": "none" if score_val >= 3 else "major",
                                "error_tags": [] if score_val >= 3 else ["ocr_misread"],
                                "rationale": "Integration check",
                                "time_spent_seconds": 35,
                            },
                        )
                        assert sub.status_code == 201

                dup = await client.post(
                    "/api/v1/reviews",
                    json={
                        "run_result_id": q1[0]["run_result_id"],
                        "reviewer_id": r1["id"],
                        "blind": True,
                        "scores": [{"dimension_key": "task_correctness", "score": 4}],
                        "severity": "none",
                        "error_tags": [],
                        "rationale": "Dup",
                        "time_spent_seconds": 5,
                    },
                )
                assert dup.status_code == 409

                agree = (await client.get(f"/api/v1/agreement?benchmark_version_id={bv_id}")).json()
                assert agree["dimensions"][0]["doubly_reviewed_n"] == 2
                assert agree["dimensions"][0]["cohens_kappa"] == 1.0

        async with db.session() as session:
            human_eval_count = (
                await session.execute(
                    text("SELECT COUNT(*) FROM evaluations WHERE evaluator_type = 'human'")
                )
            ).scalar_one()
            assert int(human_eval_count) == 4
        await db.dispose()
