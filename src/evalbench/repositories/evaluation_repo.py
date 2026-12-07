"""PostgreSQL repository for evaluations and run scoring/summary context."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload

from evalbench.db.models.benchmark import RubricDimension, TestCase
from evalbench.db.models.evaluation import Evaluation
from evalbench.db.models.run import ModelConfig, Run, RunResult
from evalbench.errors import NotFoundError
from evalbench.schemas.benchmark import RubricDimensionDTO, TestCaseAssetDTO, TestCaseDTO
from evalbench.schemas.evaluation import EvaluationCreateDTO, EvaluationDTO
from evalbench.schemas.run import ModelConfigDTO, ModelParams, RunDTO, RunResultDTO

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from evalbench.db.session import DatabaseManager


def _to_evaluation_dto(row: Evaluation) -> EvaluationDTO:
    return EvaluationDTO(
        id=row.id,
        run_result_id=row.run_result_id,
        dimension_key=row.dimension_key,
        evaluator_type=row.evaluator_type,
        evaluator_id=row.evaluator_id,
        score=row.score,
        passed=row.passed,
        rationale=row.rationale,
        created_at=row.created_at,
    )


def _to_case_dto(row: TestCase) -> TestCaseDTO:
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


def _to_result_dto(row: RunResult) -> RunResultDTO:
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


class EvaluationRepository:
    """SQLAlchemy repository persisting evaluation scores and reading scoring context."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    async def load_scoring_context(
        self, run_id: UUID
    ) -> tuple[
        RunDTO,
        tuple[TestCaseDTO, ...],
        tuple[RunResultDTO, ...],
        tuple[RubricDimensionDTO, ...],
    ]:
        """Load run metadata, test cases, run results, and rubric dimensions."""
        async with self._db.session() as session:
            run_row = (
                await session.execute(select(Run).where(Run.id == run_id))
            ).scalar_one_or_none()
            if run_row is None:
                raise NotFoundError(f"Run {run_id} not found.")

            result_rows = (
                (
                    await session.execute(
                        select(RunResult).where(RunResult.run_id == run_id).order_by(RunResult.id)
                    )
                )
                .scalars()
                .all()
            )
            case_rows = (
                (
                    await session.execute(
                        select(TestCase)
                        .options(selectinload(TestCase.assets))
                        .where(TestCase.benchmark_version_id == run_row.benchmark_version_id)
                        .order_by(TestCase.case_key)
                    )
                )
                .scalars()
                .all()
            )
            rubric_rows = (
                (
                    await session.execute(
                        select(RubricDimension)
                        .where(RubricDimension.benchmark_version_id == run_row.benchmark_version_id)
                        .order_by(RubricDimension.key)
                    )
                )
                .scalars()
                .all()
            )

            snap_total = run_row.config_snapshot.get("total_cases")
            total_cases = int(snap_total) if isinstance(snap_total, int) else len(result_rows)
            run_dto = RunDTO(
                id=run_row.id,
                benchmark_version_id=run_row.benchmark_version_id,
                model_config_id=run_row.model_config_id,
                status=run_row.status,
                idempotency_key=run_row.idempotency_key,
                config_snapshot=run_row.config_snapshot,
                git_sha=run_row.git_sha,
                package_versions=run_row.package_versions,
                seed=run_row.seed,
                started_at=run_row.started_at,
                finished_at=run_row.finished_at,
                total_cost_usd=run_row.total_cost_usd,
                error=run_row.error,
                created_at=run_row.created_at,
                completed_cases=len(result_rows),
                total_cases=total_cases,
            )
            rubric_dtos = tuple(
                RubricDimensionDTO(
                    id=r.id,
                    key=r.key,
                    name=r.name,
                    description=r.description,
                    scale_min=r.scale_min,
                    scale_max=r.scale_max,
                    pass_threshold=r.pass_threshold,
                    scoring_guide=r.scoring_guide,
                    applies_to=r.applies_to,
                )
                for r in rubric_rows
            )
            return (
                run_dto,
                tuple(_to_case_dto(c) for c in case_rows),
                tuple(_to_result_dto(res) for res in result_rows),
                rubric_dtos,
            )

    async def get_model_config(self, config_id: UUID) -> ModelConfigDTO:
        """Fetch ModelConfig for optional LLM-judge execution."""
        async with self._db.session() as session:
            row = (
                await session.execute(select(ModelConfig).where(ModelConfig.id == config_id))
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"ModelConfig {config_id} not found.")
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

    async def upsert_evaluations(
        self, items: Sequence[EvaluationCreateDTO]
    ) -> tuple[EvaluationDTO, ...]:
        """Persist evaluations idempotently on result, dimension, evaluator type, and ID."""
        if not items:
            return ()
        persisted: list[EvaluationDTO] = []
        async with self._db.session() as session, session.begin():
            for item in items:
                stmt = (
                    pg_insert(Evaluation)
                    .values(
                        run_result_id=item.run_result_id,
                        dimension_key=item.dimension_key,
                        evaluator_type=item.evaluator_type,
                        evaluator_id=item.evaluator_id,
                        score=item.score,
                        passed=item.passed,
                        rationale=item.rationale,
                    )
                    .on_conflict_do_update(
                        index_elements=[
                            "run_result_id",
                            "dimension_key",
                            "evaluator_type",
                            "evaluator_id",
                        ],
                        set_={
                            "score": item.score,
                            "passed": item.passed,
                            "rationale": item.rationale,
                        },
                    )
                    .returning(Evaluation)
                )
                row = (await session.execute(stmt)).scalar_one()
                persisted.append(_to_evaluation_dto(row))
        return tuple(persisted)

    async def list_evaluations_for_run(self, run_id: UUID) -> tuple[EvaluationDTO, ...]:
        """Return all evaluation rows associated with results of run_id."""
        async with self._db.session() as session:
            count_run = (
                await session.execute(select(func.count()).select_from(Run).where(Run.id == run_id))
            ).scalar_one()
            if int(count_run) == 0:
                raise NotFoundError(f"Run {run_id} not found.")
            stmt = (
                select(Evaluation)
                .join(RunResult, RunResult.id == Evaluation.run_result_id)
                .where(RunResult.run_id == run_id)
                .order_by(
                    Evaluation.run_result_id,
                    Evaluation.dimension_key,
                    Evaluation.evaluator_type,
                    Evaluation.evaluator_id,
                )
            )
            rows = (await session.execute(stmt)).scalars().all()
            return tuple(_to_evaluation_dto(row) for row in rows)
