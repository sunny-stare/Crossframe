"""Unit tests for RFC 9457 application/problem+json exception handling."""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
from pydantic import SecretStr

from evalbench.api.app import create_app
from evalbench.api.errors import PROBLEM_MEDIA_TYPE
from evalbench.config import Settings
from evalbench.errors import ConflictError, DatabaseUnavailableError, NotFoundError

if TYPE_CHECKING:
    from fastapi import FastAPI


def _test_app() -> FastAPI:
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://app:app@localhost:5432/app"),
        _env_file=None,
    )
    app = create_app(settings=settings)

    @app.get("/_test/not-found")
    async def _raise_not_found() -> None:
        raise NotFoundError("Benchmark version not found.")

    @app.get("/_test/conflict")
    async def _raise_conflict() -> None:
        raise ConflictError("Version is already frozen.")

    @app.get("/_test/db-down")
    async def _raise_db_down() -> None:
        raise DatabaseUnavailableError("Connection refused.")

    @app.get("/_test/validation")
    async def _validate_param(limit: int) -> dict[str, int]:
        return {"limit": limit}

    @app.get("/_test/crash")
    async def _crash() -> None:
        raise RuntimeError("sensitive-stack-secret")

    return app


async def test_domain_errors_render_problem_json() -> None:
    app = _test_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/_test/not-found")
        assert resp.status_code == 404
        assert resp.headers["content-type"] == PROBLEM_MEDIA_TYPE
        body = resp.json()
        assert body == {
            "type": "https://evalbench.local/errors/not_found",
            "title": "Resource not found",
            "status": 404,
            "detail": "Benchmark version not found.",
            "instance": "/_test/not-found",
        }

        conflict = await client.get("/_test/conflict")
        assert conflict.status_code == 409
        assert conflict.json()["type"] == "https://evalbench.local/errors/conflict"

        db_down = await client.get("/_test/db-down")
        assert db_down.status_code == 503
        assert db_down.json()["status"] == 503


async def test_validation_error_includes_errors_array() -> None:
    app = _test_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/_test/validation?limit=not-an-int")

    assert resp.status_code == 422
    assert resp.headers["content-type"] == PROBLEM_MEDIA_TYPE
    body = resp.json()
    assert body["status"] == 422
    assert body["instance"] == "/_test/validation"
    assert len(body["errors"]) == 1
    assert body["errors"][0]["field"] == "query.limit"


async def test_http_404_and_unhandled_500_never_leak_internals() -> None:
    app = _test_app()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        missing = await client.get("/api/v1/does-not-exist")
        assert missing.status_code == 404
        assert missing.headers["content-type"] == PROBLEM_MEDIA_TYPE

        crash = await client.get("/_test/crash")
        assert crash.status_code == 500
        assert crash.headers["content-type"] == PROBLEM_MEDIA_TYPE
        assert "sensitive-stack-secret" not in crash.text
        assert crash.json()["detail"] == "An unexpected internal error occurred."
