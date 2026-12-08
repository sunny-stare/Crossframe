"""FastAPI dependency providers resolved from application state."""

import hmac
from typing import Annotated

from fastapi import Header, Request

from evalbench import __version__
from evalbench.clock import UtcClock
from evalbench.config import Settings, resolve_env_secret
from evalbench.db.session import DatabaseManager
from evalbench.errors import UnauthorizedError
from evalbench.repositories.benchmark_repo import BenchmarkRepository
from evalbench.repositories.comparison_repo import ComparisonRepository
from evalbench.repositories.evaluation_repo import EvaluationRepository
from evalbench.repositories.export_repo import ExportRepository
from evalbench.repositories.health import HealthRepository
from evalbench.repositories.review_repo import ReviewRepository
from evalbench.repositories.run_repo import RunRepository
from evalbench.services.benchmark_service import BenchmarkService
from evalbench.services.comparison_service import ComparisonService
from evalbench.services.export_service import ExportService
from evalbench.services.health import HealthService
from evalbench.services.review_service import ReviewService
from evalbench.services.run_service import RunService
from evalbench.services.scoring_service import ScoringService
from evalbench.storage.assets import AssetStore, LocalAssetStore


def get_settings(request: Request) -> Settings:
    """Return validated Settings stored on FastAPI application state."""
    settings: Settings = request.app.state.settings
    return settings


def get_database_manager(request: Request) -> DatabaseManager:
    """Return the DatabaseManager stored on FastAPI application state."""
    db: DatabaseManager = request.app.state.db
    return db


def get_health_service(request: Request) -> HealthService:
    """Build a request-scoped HealthService with injected repository."""
    db = get_database_manager(request)
    return HealthService(version=__version__, probe=HealthRepository(db))


def get_benchmark_service(request: Request) -> BenchmarkService:
    """Build a BenchmarkService wired with repository, asset store, and clock."""
    db = get_database_manager(request)
    settings = get_settings(request)
    return BenchmarkService(
        repo=BenchmarkRepository(db),
        asset_store=LocalAssetStore(settings.assets_root),
        clock=UtcClock(),
        benchmarks_root=settings.benchmarks_root,
    )


def get_run_service(request: Request) -> RunService:
    """Return app-scoped RunService (or build lazily when lifespan wasn't invoked)."""
    existing: RunService | None = getattr(request.app.state, "run_service", None)
    if existing is not None:
        return existing
    db = get_database_manager(request)
    settings = get_settings(request)
    return RunService(
        repo=RunRepository(db),
        asset_store=LocalAssetStore(settings.assets_root),
        clock=UtcClock(),
        secret_resolver=resolve_env_secret,
    )


def get_scoring_service(request: Request) -> ScoringService:
    """Build a request-scoped ScoringService with repository and secret resolver."""
    db = get_database_manager(request)
    settings = get_settings(request)
    return ScoringService(
        repo=EvaluationRepository(db),
        asset_store=LocalAssetStore(settings.assets_root),
        secret_resolver=resolve_env_secret,
    )


def get_asset_store(request: Request) -> AssetStore:
    """Return local AssetStore configured on application settings."""
    return LocalAssetStore(get_settings(request).assets_root)


def get_review_service(request: Request) -> ReviewService:
    """Build a request-scoped ReviewService with repository and clock."""
    db = get_database_manager(request)
    return ReviewService(repo=ReviewRepository(db), clock=UtcClock())


def get_comparison_service(request: Request) -> ComparisonService:
    """Build a request-scoped ComparisonService with repository."""
    db = get_database_manager(request)
    return ComparisonService(repo=ComparisonRepository(db))


def get_export_service(request: Request) -> ExportService:
    """Build a request-scoped ExportService with repository."""
    db = get_database_manager(request)
    return ExportService(repo=ExportRepository(db))


def require_api_key(
    request: Request,
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> None:
    """Enforce static X-API-Key authentication on mutating endpoints when configured."""
    configured = get_settings(request).evalbench_api_key
    if configured is None:
        return
    expected = configured.get_secret_value()
    if not expected:
        return
    if x_api_key is None or not hmac.compare_digest(x_api_key, expected):
        raise UnauthorizedError("Missing or invalid X-API-Key header.")
