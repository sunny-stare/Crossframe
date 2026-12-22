"""Unit tests validating production demo deployment manifests and templates."""

from __future__ import annotations

from pathlib import Path

import yaml


def test_docker_compose_prod_structure_and_healthchecks() -> None:
    raw = yaml.safe_load(Path("docker-compose.prod.yml").read_text(encoding="utf-8"))
    services = raw["services"]
    assert set(services) == {"caddy", "db", "api", "ui"}

    assert "healthcheck" in services["db"]
    assert "healthcheck" in services["ui"]
    assert services["api"]["environment"]["DEMO_READ_ONLY"] == "true"
    assert services["ui"]["environment"]["DEMO_READ_ONLY"] == "true"
    assert "assets_data:/app/data" in services["api"]["volumes"]
    assert "assets_data:/app/data:ro" in services["ui"]["volumes"]
    assert "assets_data" in raw["volumes"]


def test_caddyfile_routes_api_docs_and_ui() -> None:
    caddy = Path("Caddyfile").read_text(encoding="utf-8")
    assert "handle /api/*" in caddy
    assert "handle /docs*" in caddy
    assert "handle /openapi.json" in caddy
    assert "reverse_proxy api:8000" in caddy
    assert "reverse_proxy ui:8501" in caddy


def test_env_prod_example_has_required_demo_keys() -> None:
    env_text = Path(".env.prod.example").read_text(encoding="utf-8")
    for key in (
        "DOMAIN=",
        "POSTGRES_PASSWORD=",
        "DATABASE_URL=",
        "ENVIRONMENT=demo",
        "DEMO_READ_ONLY=true",
        "ASSETS_ROOT=/app/data/assets",
    ):
        assert key in env_text


def test_deploy_workflow_runs_migrations_seed_and_healthcheck() -> None:
    deploy = yaml.safe_load(Path(".github/workflows/deploy.yml").read_text(encoding="utf-8"))
    steps = deploy["jobs"]["deploy"]["steps"]
    run_cmd = steps[0]["run"]
    assert "alembic upgrade head" in run_cmd
    assert "scripts.seed_demo" in run_cmd
    assert "/api/v1/health/ready" in run_cmd
