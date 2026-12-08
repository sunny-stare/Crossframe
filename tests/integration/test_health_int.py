"""Integration tests running against real PostgreSQL via testcontainers."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from testcontainers.community.postgres import PostgresContainer

from evalbench.api.app import create_app
from evalbench.config import Settings
from evalbench.db.session import DatabaseManager

_ROOT_DIR = Path(__file__).resolve().parents[2]


@pytest.mark.integration
async def test_alembic_baseline_and_health_ready() -> None:
    with PostgresContainer("postgres:16") as pg:
        raw_url = pg.get_connection_url()
        async_url = raw_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
        if async_url.startswith("postgresql://"):
            async_url = async_url.replace("postgresql://", "postgresql+asyncpg://", 1)

        alembic_cfg = Config(str(_ROOT_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(_ROOT_DIR / "migrations"))
        alembic_cfg.set_main_option("sqlalchemy.url", async_url)
        command.upgrade(alembic_cfg, "head")

        settings = Settings(database_url=SecretStr(async_url), _env_file=None)
        app = create_app(settings=settings)

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                live = await client.get("/api/v1/health/live")
                assert live.status_code == 200
                assert live.json()["database"] == "not_checked"

                ready = await client.get("/api/v1/health/ready")
                assert ready.status_code == 200
                assert ready.json()["database"] == "ok"

        db = DatabaseManager(async_url)
        try:
            async with db.session() as session:
                version_row = (
                    await session.execute(text("SELECT version_num FROM alembic_version"))
                ).scalar_one()
                assert version_row == "0006"
                tables = (
                    (
                        await session.execute(
                            text(
                                "SELECT tablename FROM pg_tables "
                                "WHERE schemaname = 'public' ORDER BY tablename"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                expected_tables = {
                    "alembic_version",
                    "audit_log",
                    "benchmarks",
                    "benchmark_versions",
                    "comparison_findings",
                    "comparisons",
                    "error_tags",
                    "evaluations",
                    "model_configs",
                    "review_error_tags",
                    "reviewers",
                    "reviews",
                    "rubric_dimensions",
                    "run_results",
                    "runs",
                    "test_case_assets",
                    "test_cases",
                }
                assert expected_tables.issubset(set(tables))
        finally:
            await db.dispose()
