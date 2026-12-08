"""Integration tests for benchmark import, freeze, read, and DB immutability triggers."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from testcontainers.community.postgres import PostgresContainer

from evalbench.api.app import create_app
from evalbench.config import Settings
from evalbench.db.session import DatabaseManager

_ROOT_DIR = Path(__file__).resolve().parents[2]


@pytest.mark.integration
async def test_import_freeze_read_and_db_trigger_immutability(tmp_path: Path) -> None:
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

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                imported1 = await client.post(
                    "/api/v1/benchmarks/import", json={"path": "demo/0.1.0"}
                )
                assert imported1.status_code == 201
                body1 = imported1.json()
                assert body1["case_count"] == 10
                assert body1["rubric_count"] == 6

                imported2 = await client.post(
                    "/api/v1/benchmarks/import", json={"path": "demo/0.1.0"}
                )
                assert imported2.status_code == 201
                assert imported2.json()["id"] == body1["id"]
                assert imported2.json()["content_hash"] == body1["content_hash"]

                frozen = await client.post(f"/api/v1/benchmark-versions/{body1['id']}/freeze")
                assert frozen.status_code == 200
                assert frozen.json()["status"] == "frozen"

                cases = await client.get(f"/api/v1/benchmark-versions/{body1['id']}/cases?limit=10")
                assert cases.status_code == 200
                assert len(cases.json()["items"]) == 10

                double_freeze = await client.post(
                    f"/api/v1/benchmark-versions/{body1['id']}/freeze"
                )
                assert double_freeze.status_code == 409

        db = DatabaseManager(async_url)
        try:
            with pytest.raises(DBAPIError, match="frozen benchmark_version"):
                async with db.session() as session, session.begin():
                    await session.execute(
                        text(
                            "UPDATE test_cases SET prompt_text = 'tampered' "
                            "WHERE case_key = 'demo-001'"
                        )
                    )
            with pytest.raises(DBAPIError, match="frozen benchmark_version"):
                async with db.session() as session, session.begin():
                    await session.execute(
                        text("DELETE FROM rubric_dimensions WHERE key = 'safety'")
                    )
        finally:
            await db.dispose()
