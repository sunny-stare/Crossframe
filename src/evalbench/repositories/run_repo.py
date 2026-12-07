"""PostgreSQL repository for model_configs, runs, and run_results."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload

from evalbench.db.models.benchmark import BenchmarkVersion, TestCase
from evalbench.db.models.run import ModelConfig, Run, RunResult
from evalbench.errors import ConflictError, NotFoundError
from evalbench.schemas.benchmark import BenchmarkVersionStatus, TestCaseAssetDTO, TestCaseDTO
from evalbench.schemas.run import (
    ModelConfigCreate,
    ModelConfigDTO,
    ModelParams,
    PaginatedRunResults,
    PaginatedRuns,
    RunCaseFilter,
    RunDTO,
    RunResultDTO,
    RunResultStatus,
    RunStatus,
    compute_params_hash,
)

if TYPE_CHECKING:
    from datetime import datetime

    from pydantic import JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession

    from evalbench.db.session import DatabaseManager
    from evalbench.engine.executor import CaseExecutionResult


def _to_model_config_dto(row: ModelConfig) -> ModelConfigDTO:
    return ModelConfigDTO(
        id=row.id,
        name=row.name,
        provider=row.provider,
        model_id=row.model_id,
        params=ModelParams.model_validate(row.params),
        params_hash=row.params_hash,
        adapter_version=row.adapter_version,
        price_input_per_mtok=row.price_input_per_mtok,
        price_output_per_mtok=row.price_output_per_mtok,
        created_at=row.created_at,
    )


def _to_run_dto(row: Run, *, completed_cases: int, total_cases: int) -> RunDTO:
    return RunDTO(
        id=row.id,
        benchmark_version_id=row.benchmark_version_id,
        model_config_id=row.model_config_id,
        status=row.status,
        idempotency_key=row.idempotency_key,
        config_snapshot=row.config_snapshot,
        git_sha=row.git_sha,
        package_versions=row.package_versions,
        seed=row.seed,
        started_at=row.started_at,
        finished_at=row.finished_at,
        total_cost_usd=row.total_cost_usd,
        error=row.error,
        created_at=row.created_at,
        completed_cases=completed_cases,
        total_cases=total_cases,
    )


def _to_run_result_dto(row: RunResult) -> RunResultDTO:
    return RunResultDTO(
        id=row.id,
        run_id=row.run_id,
        test_case_id=row.test_case_id,
        status=row.status,
        request_payload=row.request_payload,
        response_text=row.response_text,
        raw_response=row.raw_response,
        latency_ms=row.latency_ms,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        cost_usd=row.cost_usd,
        attempts=row.attempts,
        error_type=row.error_type,
        error_message=row.error_message,
        created_at=row.created_at,
    )


def _to_test_case_dto(row: TestCase) -> TestCaseDTO:
    assets = tuple(
        TestCaseAssetDTO(
            id=asset.id,
            ordinal=asset.ordinal,
            modality=asset.modality,
            uri=asset.uri,
            sha256=asset.sha256,
            mime_type=asset.mime_type,
            alt_description=asset.alt_description,
        )
        for asset in sorted(row.assets, key=lambda item: item.ordinal)
    )
    return TestCaseDTO(
        id=row.id,
        case_key=row.case_key,
        title=row.title,
        category=row.category,
        difficulty=row.difficulty,
        prompt_text=row.prompt_text,
        expected_behavior=row.expected_behavior,
        reference_answer=row.reference_answer,
        safety_relevant=row.safety_relevant,
        authored_by=row.authored_by,
        metadata=row.case_metadata,
        assets=assets,
    )


class RunRepository:
    """SQLAlchemy repository for model configurations, runs, and results."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    async def register_model_config(self, payload: ModelConfigCreate) -> ModelConfigDTO:
        """Persist a ModelConfig idempotently by (provider, model_id, params_hash)."""
        params_hash = compute_params_hash(payload.params)
        async with self._db.session() as session, session.begin():
            existing = (
                await session.execute(
                    select(ModelConfig).where(
                        ModelConfig.provider == payload.provider,
                        ModelConfig.model_id == payload.model_id,
                        ModelConfig.params_hash == params_hash,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return _to_model_config_dto(existing)

            row = ModelConfig(
                name=payload.name,
                provider=payload.provider,
                model_id=payload.model_id,
                params=payload.params.model_dump(mode="json"),
                params_hash=params_hash,
                adapter_version=payload.adapter_version,
                price_input_per_mtok=payload.price_input_per_mtok,
                price_output_per_mtok=payload.price_output_per_mtok,
            )
            session.add(row)
            await session.flush()
            return _to_model_config_dto(row)

    async def list_model_configs(self) -> tuple[ModelConfigDTO, ...]:
        """List all registered model configurations ordered by creation time."""
        async with self._db.session() as session:
            rows = (
                await session.execute(select(ModelConfig).order_by(ModelConfig.created_at))
            ).scalars()
            return tuple(_to_model_config_dto(row) for row in rows)

    async def get_model_config(self, config_id: UUID) -> ModelConfigDTO:
        """Fetch a registered ModelConfig or raise NotFoundError."""
        async with self._db.session() as session:
            row = (
                await session.execute(select(ModelConfig).where(ModelConfig.id == config_id))
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"ModelConfig {config_id} not found.")
            return _to_model_config_dto(row)

    async def ensure_frozen_benchmark_version(self, version_id: UUID) -> None:
        """Verify benchmark_version exists and is frozen."""
        async with self._db.session() as session:
            row = (
                await session.execute(
                    select(BenchmarkVersion).where(BenchmarkVersion.id == version_id)
                )
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"Benchmark version {version_id} not found.")
            if row.status != BenchmarkVersionStatus.FROZEN:
                raise ConflictError(
                    f"Benchmark version {version_id} must be frozen before running."
                )

    async def load_run_cases(
        self, version_id: UUID, case_filter: RunCaseFilter | None
    ) -> tuple[TestCaseDTO, ...]:
        """Load ordered test cases (with assets) matching optional category/limit filter."""
        async with self._db.session() as session:
            stmt = (
                select(TestCase)
                .options(selectinload(TestCase.assets))
                .where(TestCase.benchmark_version_id == version_id)
            )
            if case_filter is not None and case_filter.categories:
                stmt = stmt.where(TestCase.category.in_(case_filter.categories))
            stmt = stmt.order_by(TestCase.case_key)
            if case_filter is not None and case_filter.limit is not None:
                stmt = stmt.limit(case_filter.limit)
            rows = (await session.execute(stmt)).scalars().all()
            return tuple(_to_test_case_dto(row) for row in rows)

    async def create_run(
        self,
        *,
        benchmark_version_id: UUID,
        model_config_id: UUID,
        idempotency_key: str | None,
        config_snapshot: dict[str, JsonValue],
        git_sha: str | None,
        package_versions: dict[str, str],
        seed: int | None,
        total_cases: int,
    ) -> tuple[RunDTO, bool]:
        """Create a queued run or return existing run when Idempotency-Key matches."""
        async with self._db.session() as session, session.begin():
            if idempotency_key is not None:
                existing = (
                    await session.execute(select(Run).where(Run.idempotency_key == idempotency_key))
                ).scalar_one_or_none()
                if existing is not None:
                    completed = await self._count_results(session, existing.id)
                    snap_total = existing.config_snapshot.get("total_cases")
                    resolved_total = int(snap_total) if isinstance(snap_total, int) else total_cases
                    return _to_run_dto(
                        existing, completed_cases=completed, total_cases=resolved_total
                    ), False

            row = Run(
                benchmark_version_id=benchmark_version_id,
                model_config_id=model_config_id,
                status=RunStatus.QUEUED,
                idempotency_key=idempotency_key,
                config_snapshot=config_snapshot,
                git_sha=git_sha,
                package_versions=package_versions,
                seed=seed,
            )
            session.add(row)
            await session.flush()
            return _to_run_dto(row, completed_cases=0, total_cases=total_cases), True

    async def get_run(self, run_id: UUID) -> RunDTO:
        """Fetch a run with progress counts."""
        async with self._db.session() as session:
            row = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"Run {run_id} not found.")
            completed = await self._count_results(session, run_id)
            snap_total = row.config_snapshot.get("total_cases")
            total_cases = int(snap_total) if isinstance(snap_total, int) else completed
            return _to_run_dto(row, completed_cases=completed, total_cases=total_cases)

    async def list_runs(self, *, limit: int, cursor: str | None) -> PaginatedRuns:
        """List runs ordered newest-first with cursor pagination."""
        async with self._db.session() as session:
            stmt = select(Run)
            if cursor is not None:
                stmt = stmt.where(Run.id < UUID(cursor))
            stmt = stmt.order_by(Run.created_at.desc(), Run.id.desc()).limit(limit + 1)
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > limit
            page = rows[:limit]
            items: list[RunDTO] = []
            for row in page:
                completed = await self._count_results(session, row.id)
                snap_total = row.config_snapshot.get("total_cases")
                total_cases = int(snap_total) if isinstance(snap_total, int) else completed
                items.append(_to_run_dto(row, completed_cases=completed, total_cases=total_cases))
            next_cursor = str(page[-1].id) if has_more and page else None
            return PaginatedRuns(items=tuple(items), next_cursor=next_cursor)

    async def list_run_results(
        self,
        run_id: UUID,
        *,
        status: RunResultStatus | None,
        category: str | None,
        limit: int,
        cursor: str | None,
    ) -> PaginatedRunResults:
        """List filtered, cursor-paginated results for a run."""
        async with self._db.session() as session:
            exists = (
                await session.execute(select(Run.id).where(Run.id == run_id))
            ).scalar_one_or_none()
            if exists is None:
                raise NotFoundError(f"Run {run_id} not found.")

            stmt = select(RunResult).where(RunResult.run_id == run_id)
            if status is not None:
                stmt = stmt.where(RunResult.status == status)
            if category is not None:
                stmt = stmt.join(TestCase, TestCase.id == RunResult.test_case_id).where(
                    TestCase.category == category
                )
            if cursor is not None:
                stmt = stmt.where(RunResult.id > UUID(cursor))
            stmt = stmt.order_by(RunResult.id).limit(limit + 1)
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > limit
            page = rows[:limit]
            next_cursor = str(page[-1].id) if has_more and page else None
            return PaginatedRunResults(
                items=tuple(_to_run_result_dto(row) for row in page),
                next_cursor=next_cursor,
            )

    async def upsert_run_result(self, run_id: UUID, result: CaseExecutionResult) -> RunResultDTO:
        """Persist or update one case result immediately so crashes/resumes never duplicate."""
        async with self._db.session() as session, session.begin():
            stmt = (
                pg_insert(RunResult)
                .values(
                    run_id=run_id,
                    test_case_id=result.test_case_id,
                    status=result.status,
                    request_payload=result.request_payload,
                    response_text=result.response_text,
                    raw_response=result.raw_response,
                    latency_ms=result.latency_ms,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    cost_usd=result.cost_usd,
                    attempts=result.attempts,
                    error_type=result.error_type,
                    error_message=result.error_message,
                )
                .on_conflict_do_update(
                    index_elements=["run_id", "test_case_id"],
                    set_={
                        "status": result.status,
                        "request_payload": result.request_payload,
                        "response_text": result.response_text,
                        "raw_response": result.raw_response,
                        "latency_ms": result.latency_ms,
                        "input_tokens": result.input_tokens,
                        "output_tokens": result.output_tokens,
                        "cost_usd": result.cost_usd,
                        "attempts": result.attempts,
                        "error_type": result.error_type,
                        "error_message": result.error_message,
                    },
                )
                .returning(RunResult)
            )
            row = (await session.execute(stmt)).scalar_one()
            return _to_run_result_dto(row)

    async def get_existing_result_statuses(self, run_id: UUID) -> dict[UUID, RunResultStatus]:
        """Fetch map of test_case_id -> RunResultStatus for resume planning."""
        async with self._db.session() as session:
            rows = (
                await session.execute(
                    select(RunResult.test_case_id, RunResult.status).where(
                        RunResult.run_id == run_id
                    )
                )
            ).all()
            return dict(rows)

    async def update_run_state(
        self,
        run_id: UUID,
        *,
        status: RunStatus,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        error: str | None = None,
    ) -> RunDTO:
        """Transition run status, timestamps, and aggregated cost_usd."""
        async with self._db.session() as session, session.begin():
            row = (await session.execute(select(Run).where(Run.id == run_id))).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"Run {run_id} not found.")
            row.status = status
            if started_at is not None:
                row.started_at = started_at
            if finished_at is not None:
                row.finished_at = finished_at
            row.error = error
            total_cost = (
                await session.execute(
                    select(func.coalesce(func.sum(RunResult.cost_usd), Decimal("0"))).where(
                        RunResult.run_id == run_id
                    )
                )
            ).scalar_one()
            row.total_cost_usd = total_cost
            await session.flush()
            completed = await self._count_results(session, run_id)
            snap_total = row.config_snapshot.get("total_cases")
            total_cases = int(snap_total) if isinstance(snap_total, int) else completed
            return _to_run_dto(row, completed_cases=completed, total_cases=total_cases)

    async def _count_results(self, session: AsyncSession, run_id: UUID) -> int:
        count = (
            await session.execute(
                select(func.count()).select_from(RunResult).where(RunResult.run_id == run_id)
            )
        ).scalar_one()
        return int(count)
