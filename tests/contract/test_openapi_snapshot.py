"""Contract test verifying OpenAPI schema matches committed snapshot."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import SecretStr

from evalbench.api.app import create_app
from evalbench.config import Settings

_SNAPSHOT_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "openapi_snapshot.json"


def test_openapi_matches_committed_snapshot() -> None:
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://u:p@localhost:5432/db"),
        _env_file=None,
    )
    app = create_app(settings=settings)
    current = app.openapi()
    expected = json.loads(_SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert current == expected

    paths = current["paths"]
    for required in (
        "/api/v1/comparisons",
        "/api/v1/comparisons/{comparison_id}",
        "/api/v1/comparisons/{comparison_id}/findings",
        "/api/v1/runs/{run_id}/export",
        "/api/v1/comparisons/{comparison_id}/export",
    ):
        assert required in paths
