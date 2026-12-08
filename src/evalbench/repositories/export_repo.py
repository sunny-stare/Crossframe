"""PostgreSQL repository loading full run and comparison contexts for report exports."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from evalbench.db.models.benchmark import Benchmark, BenchmarkVersion, TestCase
from evalbench.db.models.comparison import Comparison, ComparisonFinding
from evalbench.db.models.evaluation import Evaluation
from evalbench.db.models.review import ErrorTag, Review, ReviewErrorTag
from evalbench.db.models.run import ModelConfig, Run, RunResult
from evalbench.errors import NotFoundError
from evalbench.schemas.comparison import (
    ComparisonDTO,
    ComparisonFindingDTO,
    ComparisonSummaryPayload,
)
from evalbench.schemas.export import ExportReviewItem, ExportScoreItem
from evalbench.schemas.run import ModelConfigDTO, ModelParams, RunDTO, RunResultStatus

if TYPE_CHECKING:
    from decimal import Decimal
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from evalbench.db.session import DatabaseManager


@dataclass(frozen=True)
class ExportRunResultRecord:
    """Joined run result + test case + evaluations + reviews for export."""

    run_result_id: UUID
    case_key: str
    status: RunResultStatus
    prompt_text: str
    response_text: str | None
    latency_ms: int | None
    cost_usd: Decimal | None
    scores: tuple[ExportScoreItem, ...]
    reviews: tuple[ExportReviewItem, ...]


@dataclass(frozen=True)
class RunExportContext:
    """Complete run provenance and per-case results needed for JSON/CSV export."""

    run: RunDTO
    model: ModelConfigDTO
    benchmark_slug: str
    benchmark_version: str
    content_hash: str | None
    results: tuple[ExportRunResultRecord, ...]


def _to_run_dto(row: Run, completed_cases: int) -> RunDTO:
    snap_total = row.config_snapshot.get("total_cases")
    total_cases = int(snap_total) if isinstance(snap_total, int) else completed_cases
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


def _to_model_dto(row: ModelConfig) -> ModelConfigDTO:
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


class ExportRepository:
    """SQLAlchemy repository assembling full run and comparison export contexts."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    async def load_run_export_context(self, run_id: UUID) -> RunExportContext:
        """Load run, model, benchmark metadata, results, scores, and human reviews."""
        async with self._db.session() as session:
            header = (
                await session.execute(
                    select(Run, ModelConfig, BenchmarkVersion, Benchmark)
                    .join(ModelConfig, ModelConfig.id == Run.model_config_id)
                    .join(BenchmarkVersion, BenchmarkVersion.id == Run.benchmark_version_id)
                    .join(Benchmark, Benchmark.id == BenchmarkVersion.benchmark_id)
                    .where(Run.id == run_id)
                )
            ).one_or_none()
            if header is None:
                raise NotFoundError(f"Run {run_id} not found.")
            run_row, model_row, bv_row, bench_row = header

            rr_rows = (
                await session.execute(
                    select(RunResult, TestCase)
                    .join(TestCase, TestCase.id == RunResult.test_case_id)
                    .where(RunResult.run_id == run_id)
                    .order_by(TestCase.case_key)
                )
            ).all()
            result_ids = [rr.id for rr, _tc in rr_rows]
            scores_by_res = await self._load_scores(session, result_ids)
            reviews_by_res = await self._load_reviews(session, result_ids)

            records = tuple(
                ExportRunResultRecord(
                    run_result_id=rr.id,
                    case_key=tc.case_key,
                    status=rr.status,
                    prompt_text=tc.prompt_text,
                    response_text=rr.response_text,
                    latency_ms=rr.latency_ms,
                    cost_usd=rr.cost_usd,
                    scores=tuple(scores_by_res.get(rr.id, ())),
                    reviews=tuple(reviews_by_res.get(rr.id, ())),
                )
                for rr, tc in rr_rows
            )
            return RunExportContext(
                run=_to_run_dto(run_row, len(records)),
                model=_to_model_dto(model_row),
                benchmark_slug=bench_row.slug,
                benchmark_version=bv_row.version,
                content_hash=bv_row.content_hash,
                results=records,
            )

    async def _load_scores(
        self, session: AsyncSession, result_ids: list[UUID]
    ) -> dict[UUID, list[ExportScoreItem]]:
        grouped: dict[UUID, list[ExportScoreItem]] = defaultdict(list)
        if not result_ids:
            return grouped
        rows = (
            await session.execute(
                select(Evaluation)
                .where(Evaluation.run_result_id.in_(result_ids))
                .order_by(
                    Evaluation.dimension_key,
                    Evaluation.evaluator_type,
                    Evaluation.evaluator_id,
                )
            )
        ).scalars()
        for ev in rows:
            grouped[ev.run_result_id].append(
                ExportScoreItem(
                    dimension_key=ev.dimension_key,
                    evaluator_type=ev.evaluator_type.value,
                    evaluator_id=ev.evaluator_id,
                    score=ev.score,
                    passed=ev.passed,
                    rationale=ev.rationale,
                )
            )
        return grouped

    async def _load_reviews(
        self, session: AsyncSession, result_ids: list[UUID]
    ) -> dict[UUID, list[ExportReviewItem]]:
        grouped: dict[UUID, list[ExportReviewItem]] = defaultdict(list)
        if not result_ids:
            return grouped
        rev_rows = (
            (
                await session.execute(
                    select(Review)
                    .options(selectinload(Review.tag_links))
                    .where(Review.run_result_id.in_(result_ids))
                    .order_by(Review.submitted_at)
                )
            )
            .scalars()
            .all()
        )
        tag_ids = {link.error_tag_id for rev in rev_rows for link in rev.tag_links}
        tag_map: dict[UUID, str] = {}
        if tag_ids:
            tag_rows = (
                await session.execute(select(ErrorTag).where(ErrorTag.id.in_(tag_ids)))
            ).scalars()
            tag_map = {tag.id: tag.key for tag in tag_rows}

        links_by_rev: dict[UUID, list[str]] = defaultdict(list)
        if rev_rows:
            link_rows = (
                await session.execute(
                    select(ReviewErrorTag).where(
                        ReviewErrorTag.review_id.in_([rev.id for rev in rev_rows])
                    )
                )
            ).scalars()
            for link in link_rows:
                if link.error_tag_id in tag_map:
                    links_by_rev[link.review_id].append(tag_map[link.error_tag_id])

        for rev in rev_rows:
            grouped[rev.run_result_id].append(
                ExportReviewItem(
                    reviewer_id=rev.reviewer_id,
                    severity=rev.severity.value,
                    rationale=rev.rationale,
                    time_spent_seconds=rev.time_spent_seconds,
                    blind=rev.blind,
                    error_tags=tuple(sorted(links_by_rev.get(rev.id, ()))),
                )
            )
        return grouped

    async def load_comparison_export_context(
        self, comparison_id: UUID
    ) -> tuple[ComparisonDTO, tuple[ComparisonFindingDTO, ...]]:
        """Load persisted comparison and all findings joined with case_key."""
        async with self._db.session() as session:
            comp = (
                await session.execute(select(Comparison).where(Comparison.id == comparison_id))
            ).scalar_one_or_none()
            if comp is None:
                raise NotFoundError(f"Comparison {comparison_id} not found.")

            rows = (
                await session.execute(
                    select(ComparisonFinding, TestCase.case_key)
                    .join(TestCase, TestCase.id == ComparisonFinding.test_case_id)
                    .where(ComparisonFinding.comparison_id == comparison_id)
                    .order_by(TestCase.case_key, ComparisonFinding.dimension_key)
                )
            ).all()

            comp_dto = ComparisonDTO(
                id=comp.id,
                baseline_run_id=comp.baseline_run_id,
                candidate_run_id=comp.candidate_run_id,
                created_at=comp.created_at,
                summary=ComparisonSummaryPayload.model_validate(comp.summary),
            )
            finding_dtos = tuple(
                ComparisonFindingDTO(
                    id=finding.id,
                    comparison_id=finding.comparison_id,
                    test_case_id=finding.test_case_id,
                    case_key=case_key,
                    dimension_key=finding.dimension_key,
                    baseline_score=finding.baseline_score,
                    candidate_score=finding.candidate_score,
                    delta=finding.delta,
                    kind=finding.kind,
                    evaluator_basis=finding.evaluator_basis,
                )
                for finding, case_key in rows
            )
            return comp_dto, finding_dtos
