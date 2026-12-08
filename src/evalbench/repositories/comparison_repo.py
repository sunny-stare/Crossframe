"""PostgreSQL repository for run comparisons, findings, and audit log entries."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from evalbench.db.models.benchmark import TestCase
from evalbench.db.models.comparison import AuditLog, Comparison, ComparisonFinding
from evalbench.db.models.evaluation import Evaluation
from evalbench.db.models.review import ErrorTag, Review, ReviewErrorTag
from evalbench.db.models.run import Run, RunResult
from evalbench.errors import NotFoundError
from evalbench.schemas.comparison import (
    ComparisonDTO,
    ComparisonFindingDTO,
    ComparisonSummaryPayload,
    EvaluatorBasis,
    FindingKind,
    PaginatedComparisons,
    PaginatedFindings,
)
from evalbench.schemas.run import RunDTO

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic import JsonValue
    from sqlalchemy.ext.asyncio import AsyncSession

    from evalbench.db.session import DatabaseManager
    from evalbench.schemas.evaluation import EvaluatorType


@dataclass(frozen=True)
class RunEvaluationRecord:
    """Flat evaluation row joined with test case metadata for comparison."""

    run_result_id: UUID
    test_case_id: UUID
    case_key: str
    dimension_key: str
    evaluator_type: EvaluatorType
    evaluator_id: str
    score: int
    passed: bool


@dataclass(frozen=True)
class RunReviewRecord:
    """Human review rationale and taxonomy tags attached to a run result."""

    run_result_id: UUID
    test_case_id: UUID
    reviewer_id: UUID
    severity: str
    rationale: str
    time_spent_seconds: int
    blind: bool
    error_tags: tuple[str, ...]


@dataclass(frozen=True)
class RunComparisonContext:
    """Loaded run metadata, evaluations, and human reviews needed for comparison."""

    run: RunDTO
    evaluations: tuple[RunEvaluationRecord, ...]
    reviews: tuple[RunReviewRecord, ...]


@dataclass(frozen=True)
class ComparisonFindingCreate:
    """Input row persisted into comparison_findings."""

    test_case_id: UUID
    case_key: str
    dimension_key: str
    baseline_score: int
    candidate_score: int
    delta: int
    kind: FindingKind
    evaluator_basis: EvaluatorBasis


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


def _to_comparison_dto(row: Comparison) -> ComparisonDTO:
    return ComparisonDTO(
        id=row.id,
        baseline_run_id=row.baseline_run_id,
        candidate_run_id=row.candidate_run_id,
        created_at=row.created_at,
        summary=ComparisonSummaryPayload.model_validate(row.summary),
    )


def _to_finding_dto(row: ComparisonFinding, case_key: str) -> ComparisonFindingDTO:
    return ComparisonFindingDTO(
        id=row.id,
        comparison_id=row.comparison_id,
        test_case_id=row.test_case_id,
        case_key=case_key,
        dimension_key=row.dimension_key,
        baseline_score=row.baseline_score,
        candidate_score=row.candidate_score,
        delta=row.delta,
        kind=row.kind,
        evaluator_basis=row.evaluator_basis,
    )


class ComparisonRepository:
    """SQLAlchemy repository managing comparisons, findings, and audit logs."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    async def load_run_context(self, run_id: UUID) -> RunComparisonContext:
        """Load run, evaluations, and human reviews for comparison or raise NotFoundError."""
        async with self._db.session() as session:
            run_row = (
                await session.execute(select(Run).where(Run.id == run_id))
            ).scalar_one_or_none()
            if run_row is None:
                raise NotFoundError(f"Run {run_id} not found.")

            result_rows = (
                await session.execute(
                    select(RunResult, TestCase.case_key)
                    .join(TestCase, TestCase.id == RunResult.test_case_id)
                    .where(RunResult.run_id == run_id)
                )
            ).all()
            case_by_result = {rr.id: (rr.test_case_id, case_key) for rr, case_key in result_rows}
            evals = await self._load_evaluations(session, run_id, case_by_result)
            reviews = await self._load_reviews(session, run_id, case_by_result)
            return RunComparisonContext(
                run=_to_run_dto(run_row, len(result_rows)),
                evaluations=evals,
                reviews=reviews,
            )

    async def _load_evaluations(
        self,
        session: AsyncSession,
        run_id: UUID,
        case_by_result: dict[UUID, tuple[UUID, str]],
    ) -> tuple[RunEvaluationRecord, ...]:
        rows = (
            (
                await session.execute(
                    select(Evaluation)
                    .join(RunResult, RunResult.id == Evaluation.run_result_id)
                    .where(RunResult.run_id == run_id)
                    .order_by(Evaluation.run_result_id, Evaluation.dimension_key)
                )
            )
            .scalars()
            .all()
        )
        out: list[RunEvaluationRecord] = []
        for ev in rows:
            case_id, case_key = case_by_result[ev.run_result_id]
            out.append(
                RunEvaluationRecord(
                    run_result_id=ev.run_result_id,
                    test_case_id=case_id,
                    case_key=case_key,
                    dimension_key=ev.dimension_key,
                    evaluator_type=ev.evaluator_type,
                    evaluator_id=ev.evaluator_id,
                    score=ev.score,
                    passed=ev.passed,
                )
            )
        return tuple(out)

    async def _load_reviews(
        self,
        session: AsyncSession,
        run_id: UUID,
        case_by_result: dict[UUID, tuple[UUID, str]],
    ) -> tuple[RunReviewRecord, ...]:
        review_rows = (
            (
                await session.execute(
                    select(Review)
                    .join(RunResult, RunResult.id == Review.run_result_id)
                    .options(selectinload(Review.tag_links))
                    .where(RunResult.run_id == run_id)
                    .order_by(Review.submitted_at)
                )
            )
            .scalars()
            .all()
        )
        tag_ids = {link.error_tag_id for rev in review_rows for link in rev.tag_links}
        tag_keys_by_id: dict[UUID, str] = {}
        if tag_ids:
            tag_rows = (
                await session.execute(select(ErrorTag).where(ErrorTag.id.in_(tag_ids)))
            ).scalars()
            tag_keys_by_id = {tag.id: tag.key for tag in tag_rows}

        tags_by_review: dict[UUID, list[str]] = defaultdict(list)
        if review_rows:
            link_rows = (
                await session.execute(
                    select(ReviewErrorTag).where(
                        ReviewErrorTag.review_id.in_([rev.id for rev in review_rows])
                    )
                )
            ).scalars()
            for link in link_rows:
                if link.error_tag_id in tag_keys_by_id:
                    tags_by_review[link.review_id].append(tag_keys_by_id[link.error_tag_id])

        return tuple(
            RunReviewRecord(
                run_result_id=rev.run_result_id,
                test_case_id=case_by_result[rev.run_result_id][0],
                reviewer_id=rev.reviewer_id,
                severity=rev.severity.value,
                rationale=rev.rationale,
                time_spent_seconds=rev.time_spent_seconds,
                blind=rev.blind,
                error_tags=tuple(sorted(tags_by_review.get(rev.id, ()))),
            )
            for rev in review_rows
        )

    async def get_by_runs(
        self, baseline_run_id: UUID, candidate_run_id: UUID
    ) -> ComparisonDTO | None:
        """Fetch an existing comparison for (baseline_run_id, candidate_run_id), if present."""
        async with self._db.session() as session:
            row = (
                await session.execute(
                    select(Comparison).where(
                        Comparison.baseline_run_id == baseline_run_id,
                        Comparison.candidate_run_id == candidate_run_id,
                    )
                )
            ).scalar_one_or_none()
            return _to_comparison_dto(row) if row is not None else None

    async def create_comparison(
        self,
        *,
        baseline_run_id: UUID,
        candidate_run_id: UUID,
        summary: ComparisonSummaryPayload,
        findings: Sequence[ComparisonFindingCreate],
        audit_payload: dict[str, JsonValue],
    ) -> ComparisonDTO:
        """Persist comparison header, findings, and audit log entry atomically."""
        async with self._db.session() as session, session.begin():
            comp = Comparison(
                baseline_run_id=baseline_run_id,
                candidate_run_id=candidate_run_id,
                summary=summary.model_dump(mode="json"),
            )
            session.add(comp)
            await session.flush()

            for item in findings:
                session.add(
                    ComparisonFinding(
                        comparison_id=comp.id,
                        test_case_id=item.test_case_id,
                        dimension_key=item.dimension_key,
                        baseline_score=item.baseline_score,
                        candidate_score=item.candidate_score,
                        delta=item.delta,
                        kind=item.kind,
                        evaluator_basis=item.evaluator_basis,
                    )
                )
            session.add(
                AuditLog(
                    actor="system",
                    action="comparison.created",
                    entity="comparison",
                    entity_id=comp.id,
                    payload=audit_payload,
                )
            )
            await session.flush()
            return _to_comparison_dto(comp)

    async def get_comparison(self, comparison_id: UUID) -> ComparisonDTO:
        """Fetch a persisted comparison by ID or raise NotFoundError."""
        async with self._db.session() as session:
            row = (
                await session.execute(select(Comparison).where(Comparison.id == comparison_id))
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"Comparison {comparison_id} not found.")
            return _to_comparison_dto(row)

    async def list_comparisons(self, *, limit: int, cursor: str | None) -> PaginatedComparisons:
        """List comparisons ordered newest-first with cursor pagination."""
        async with self._db.session() as session:
            stmt = select(Comparison)
            if cursor is not None:
                stmt = stmt.where(Comparison.id < UUID(cursor))
            stmt = stmt.order_by(Comparison.created_at.desc(), Comparison.id.desc()).limit(
                limit + 1
            )
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > limit
            page = rows[:limit]
            next_cursor = str(page[-1].id) if has_more and page else None
            return PaginatedComparisons(
                items=tuple(_to_comparison_dto(row) for row in page),
                next_cursor=next_cursor,
            )

    async def list_findings(
        self,
        comparison_id: UUID,
        *,
        kind: FindingKind | None = None,
        dimension_key: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> PaginatedFindings:
        """List cursor-paginated findings for a comparison with optional kind/dimension filters."""
        async with self._db.session() as session:
            exists = (
                await session.execute(select(Comparison.id).where(Comparison.id == comparison_id))
            ).scalar_one_or_none()
            if exists is None:
                raise NotFoundError(f"Comparison {comparison_id} not found.")

            stmt = (
                select(ComparisonFinding, TestCase.case_key)
                .join(TestCase, TestCase.id == ComparisonFinding.test_case_id)
                .where(ComparisonFinding.comparison_id == comparison_id)
            )
            if kind is not None:
                stmt = stmt.where(ComparisonFinding.kind == kind)
            if dimension_key is not None:
                stmt = stmt.where(ComparisonFinding.dimension_key == dimension_key)
            if cursor is not None:
                stmt = stmt.where(ComparisonFinding.id > UUID(cursor))
            stmt = stmt.order_by(ComparisonFinding.id).limit(limit + 1)
            rows = list((await session.execute(stmt)).all())
            has_more = len(rows) > limit
            page = rows[:limit]
            next_cursor = str(page[-1][0].id) if has_more and page else None
            return PaginatedFindings(
                items=tuple(_to_finding_dto(finding, case_key) for finding, case_key in page),
                next_cursor=next_cursor,
            )
