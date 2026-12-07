"""PostgreSQL repository for human reviewers, review queue, reviews, tags, and agreement."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from evalbench.db.models.benchmark import RubricDimension, TestCase
from evalbench.db.models.evaluation import Evaluation
from evalbench.db.models.review import ErrorTag, Review, Reviewer, ReviewErrorTag
from evalbench.db.models.run import ModelConfig, Run, RunResult
from evalbench.errors import ConflictError, NotFoundError, ValidationDomainError
from evalbench.schemas.benchmark import RubricDimensionDTO, TestCaseAssetDTO
from evalbench.schemas.evaluation import EvaluatorType
from evalbench.schemas.review import (
    ErrorTagDTO,
    ReviewDimensionScoreInput,
    ReviewDTO,
    ReviewerCreate,
    ReviewerDTO,
    ReviewSubmitRequest,
)

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from evalbench.db.session import DatabaseManager


@dataclass(frozen=True)
class QueueCandidateRecord:
    """Raw persisted data needed by ReviewService to rank and blind-filter queue items."""

    run_result_id: UUID
    run_id: UUID
    benchmark_version_id: UUID
    test_case_id: UUID
    case_key: str
    title: str
    category: str
    prompt_text: str
    expected_behavior: str
    response_text: str | None
    assets: tuple[TestCaseAssetDTO, ...]
    rubric: tuple[RubricDimensionDTO, ...]
    reviewer_ids: frozenset[UUID]
    has_rule_human_disagreement: bool
    model_name: str
    provider: str


@dataclass(frozen=True)
class HumanScoreRecord:
    """Flat human evaluation tuple used to compute inter-rater agreement."""

    dimension_key: str
    run_result_id: UUID
    reviewer_id: str
    score: int
    passed: bool


def _to_reviewer_dto(row: Reviewer) -> ReviewerDTO:
    return ReviewerDTO(
        id=row.id,
        display_name=row.display_name,
        email=row.email,
        role=row.role,
        created_at=row.created_at,
    )


def _to_error_tag_dto(row: ErrorTag) -> ErrorTagDTO:
    return ErrorTagDTO(
        id=row.id,
        taxonomy_version=row.taxonomy_version,
        key=row.key,
        name=row.name,
        description=row.description,
    )


class ReviewRepository:
    """SQLAlchemy repository for human review workflows and agreement queries."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    async def create_reviewer(self, payload: ReviewerCreate) -> ReviewerDTO:
        """Create a reviewer or raise ConflictError if email already exists."""
        async with self._db.session() as session, session.begin():
            existing = (
                await session.execute(select(Reviewer).where(Reviewer.email == payload.email))
            ).scalar_one_or_none()
            if existing is not None:
                raise ConflictError(f"Reviewer with email {payload.email!r} already exists.")
            row = Reviewer(
                display_name=payload.display_name,
                email=payload.email,
                role=payload.role,
            )
            session.add(row)
            await session.flush()
            return _to_reviewer_dto(row)

    async def list_reviewers(self) -> tuple[ReviewerDTO, ...]:
        """List all registered reviewers ordered by creation time."""
        async with self._db.session() as session:
            rows = (await session.execute(select(Reviewer).order_by(Reviewer.created_at))).scalars()
            return tuple(_to_reviewer_dto(row) for row in rows)

    async def ensure_reviewer_exists(self, reviewer_id: UUID) -> ReviewerDTO:
        """Return ReviewerDTO or raise NotFoundError."""
        async with self._db.session() as session:
            row = (
                await session.execute(select(Reviewer).where(Reviewer.id == reviewer_id))
            ).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"Reviewer {reviewer_id} not found.")
            return _to_reviewer_dto(row)

    async def list_error_tags(self) -> tuple[ErrorTagDTO, ...]:
        """List seeded error taxonomy tags ordered by key."""
        async with self._db.session() as session:
            rows = (await session.execute(select(ErrorTag).order_by(ErrorTag.key))).scalars()
            return tuple(_to_error_tag_dto(row) for row in rows)

    async def get_rubric_for_result(self, run_result_id: UUID) -> tuple[RubricDimensionDTO, ...]:
        """Return rubric dimensions for the benchmark version associated with run_result_id."""
        async with self._db.session() as session:
            version_id = (
                await session.execute(
                    select(Run.benchmark_version_id)
                    .join(RunResult, RunResult.run_id == Run.id)
                    .where(RunResult.id == run_result_id)
                )
            ).scalar_one_or_none()
            if version_id is None:
                raise NotFoundError(f"RunResult {run_result_id} not found.")
            rows = (
                await session.execute(
                    select(RubricDimension)
                    .where(RubricDimension.benchmark_version_id == version_id)
                    .order_by(RubricDimension.key)
                )
            ).scalars()
            return tuple(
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
                for r in rows
            )

    async def load_queue_candidates(
        self,
        *,
        benchmark_version_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> tuple[QueueCandidateRecord, ...]:
        """Load run results with case, rubric, existing reviewers, and disagreement status."""
        async with self._db.session() as session:
            stmt = (
                select(RunResult, Run, ModelConfig, TestCase)
                .join(Run, Run.id == RunResult.run_id)
                .join(ModelConfig, ModelConfig.id == Run.model_config_id)
                .join(TestCase, TestCase.id == RunResult.test_case_id)
                .options(selectinload(TestCase.assets))
                .order_by(TestCase.case_key, RunResult.id)
            )
            if benchmark_version_id is not None:
                stmt = stmt.where(Run.benchmark_version_id == benchmark_version_id)
            if run_id is not None:
                stmt = stmt.where(RunResult.run_id == run_id)

            joined_rows = (await session.execute(stmt)).all()
            if not joined_rows:
                return ()

            version_ids = {run_row.benchmark_version_id for _rr, run_row, _mc, _tc in joined_rows}
            rubrics_by_ver = await self._load_rubrics_by_version(session, version_ids)
            result_ids = [rr.id for rr, _run, _mc, _tc in joined_rows]
            reviews_by_result = await self._load_reviewers_by_result(session, result_ids)
            disagreements = await self._load_rule_human_disagreements(session, result_ids)

            candidates: list[QueueCandidateRecord] = []
            for rr, run_row, mc_row, tc_row in joined_rows:
                assets = tuple(
                    TestCaseAssetDTO(
                        id=a.id,
                        ordinal=a.ordinal,
                        modality=a.modality,
                        uri=a.uri,
                        sha256=a.sha256,
                        mime_type=a.mime_type,
                        alt_description=a.alt_description,
                    )
                    for a in sorted(tc_row.assets, key=lambda item: item.ordinal)
                )
                candidates.append(
                    QueueCandidateRecord(
                        run_result_id=rr.id,
                        run_id=rr.run_id,
                        benchmark_version_id=run_row.benchmark_version_id,
                        test_case_id=rr.test_case_id,
                        case_key=tc_row.case_key,
                        title=tc_row.title,
                        category=tc_row.category,
                        prompt_text=tc_row.prompt_text,
                        expected_behavior=tc_row.expected_behavior,
                        response_text=rr.response_text,
                        assets=assets,
                        rubric=rubrics_by_ver.get(run_row.benchmark_version_id, ()),
                        reviewer_ids=frozenset(reviews_by_result.get(rr.id, ())),
                        has_rule_human_disagreement=rr.id in disagreements,
                        model_name=mc_row.name,
                        provider=mc_row.provider,
                    )
                )
            return tuple(candidates)

    async def submit_review_atomic(
        self,
        req: ReviewSubmitRequest,
        *,
        dimension_passed: dict[str, bool],
        submitted_at: datetime,
    ) -> ReviewDTO:
        """Atomically insert Review, ReviewErrorTag links, and human Evaluation rows."""
        async with self._db.session() as session, session.begin():
            rr = (
                await session.execute(select(RunResult).where(RunResult.id == req.run_result_id))
            ).scalar_one_or_none()
            if rr is None:
                raise NotFoundError(f"RunResult {req.run_result_id} not found.")
            rev = (
                await session.execute(select(Reviewer).where(Reviewer.id == req.reviewer_id))
            ).scalar_one_or_none()
            if rev is None:
                raise NotFoundError(f"Reviewer {req.reviewer_id} not found.")

            duplicate = (
                await session.execute(
                    select(Review.id).where(
                        Review.run_result_id == req.run_result_id,
                        Review.reviewer_id == req.reviewer_id,
                    )
                )
            ).scalar_one_or_none()
            if duplicate is not None:
                raise ConflictError("Reviewer has already submitted a review for this result.")

            unique_tags = tuple(dict.fromkeys(req.error_tags))
            tag_rows: list[ErrorTag] = []
            if unique_tags:
                tag_rows = list(
                    (await session.execute(select(ErrorTag).where(ErrorTag.key.in_(unique_tags))))
                    .scalars()
                    .all()
                )
                found_keys = {t.key for t in tag_rows}
                unknown = sorted(set(unique_tags) - found_keys)
                if unknown:
                    raise ValidationDomainError(f"Unknown error tag(s): {', '.join(unknown)}")

            review_row = Review(
                run_result_id=req.run_result_id,
                reviewer_id=req.reviewer_id,
                severity=req.severity,
                rationale=req.rationale,
                time_spent_seconds=req.time_spent_seconds,
                blind=req.blind,
                submitted_at=submitted_at,
            )
            session.add(review_row)
            await session.flush()

            for tag in tag_rows:
                session.add(ReviewErrorTag(review_id=review_row.id, error_tag_id=tag.id))

            for score_item in req.scores:
                session.add(
                    Evaluation(
                        run_result_id=req.run_result_id,
                        dimension_key=score_item.dimension_key,
                        evaluator_type=EvaluatorType.HUMAN,
                        evaluator_id=str(req.reviewer_id),
                        score=score_item.score,
                        passed=dimension_passed[score_item.dimension_key],
                        rationale=req.rationale,
                    )
                )

            await session.flush()
            return ReviewDTO(
                id=review_row.id,
                run_result_id=review_row.run_result_id,
                reviewer_id=review_row.reviewer_id,
                severity=review_row.severity,
                rationale=review_row.rationale,
                time_spent_seconds=review_row.time_spent_seconds,
                blind=review_row.blind,
                submitted_at=review_row.submitted_at,
                error_tags=unique_tags,
                scores=tuple(
                    ReviewDimensionScoreInput(dimension_key=s.dimension_key, score=s.score)
                    for s in req.scores
                ),
            )

    async def load_human_scores_for_version(
        self, benchmark_version_id: UUID, *, dimension: str | None = None
    ) -> tuple[HumanScoreRecord, ...]:
        """Fetch all human evaluation scores across runs of a benchmark version."""
        async with self._db.session() as session:
            stmt = (
                select(Evaluation)
                .join(RunResult, RunResult.id == Evaluation.run_result_id)
                .join(Run, Run.id == RunResult.run_id)
                .where(
                    Run.benchmark_version_id == benchmark_version_id,
                    Evaluation.evaluator_type == EvaluatorType.HUMAN,
                )
                .order_by(
                    Evaluation.dimension_key, Evaluation.run_result_id, Evaluation.evaluator_id
                )
            )
            if dimension is not None:
                stmt = stmt.where(Evaluation.dimension_key == dimension)
            rows = (await session.execute(stmt)).scalars().all()
            return tuple(
                HumanScoreRecord(
                    dimension_key=row.dimension_key,
                    run_result_id=row.run_result_id,
                    reviewer_id=row.evaluator_id,
                    score=row.score,
                    passed=row.passed,
                )
                for row in rows
            )

    async def _load_rubrics_by_version(
        self, session: AsyncSession, version_ids: set[UUID]
    ) -> dict[UUID, tuple[RubricDimensionDTO, ...]]:
        rows = (
            await session.execute(
                select(RubricDimension)
                .where(RubricDimension.benchmark_version_id.in_(version_ids))
                .order_by(RubricDimension.key)
            )
        ).scalars()
        grouped: dict[UUID, list[RubricDimensionDTO]] = defaultdict(list)
        for r in rows:
            grouped[r.benchmark_version_id].append(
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
            )
        return {vid: tuple(items) for vid, items in grouped.items()}

    async def _load_reviewers_by_result(
        self, session: AsyncSession, result_ids: list[UUID]
    ) -> dict[UUID, list[UUID]]:
        rows = (
            await session.execute(
                select(Review.run_result_id, Review.reviewer_id).where(
                    Review.run_result_id.in_(result_ids)
                )
            )
        ).all()
        grouped: dict[UUID, list[UUID]] = defaultdict(list)
        for rr_id, rev_id in rows:
            grouped[rr_id].append(rev_id)
        return grouped

    async def _load_rule_human_disagreements(
        self, session: AsyncSession, result_ids: list[UUID]
    ) -> set[UUID]:
        rows = (
            await session.execute(
                select(
                    Evaluation.run_result_id,
                    Evaluation.dimension_key,
                    Evaluation.evaluator_type,
                    Evaluation.passed,
                ).where(Evaluation.run_result_id.in_(result_ids))
            )
        ).all()
        by_key: dict[tuple[UUID, str], dict[EvaluatorType, set[bool]]] = defaultdict(
            lambda: defaultdict(set)
        )
        for rr_id, dim_key, ev_type, passed in rows:
            by_key[(rr_id, dim_key)][ev_type].add(passed)
        disagreed: set[UUID] = set()
        for (rr_id, _dim_key), by_type in by_key.items():
            rule_vals = by_type.get(EvaluatorType.RULE)
            human_vals = by_type.get(EvaluatorType.HUMAN)
            if rule_vals and human_vals and rule_vals != human_vals:
                disagreed.add(rr_id)
        return disagreed
