"""Business logic for human review queue prioritization, atomic review submission, and agreement."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Literal, Protocol

from evalbench.errors import ValidationDomainError
from evalbench.metrics.agreement import cohens_kappa_binary, krippendorffs_alpha_ordinal
from evalbench.schemas.review import (
    AgreementReportResponse,
    DimensionAgreementDTO,
    ErrorTagDTO,
    ReviewDTO,
    ReviewerCreate,
    ReviewerDTO,
    ReviewQueueItemDTO,
    ReviewSubmitRequest,
)

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from evalbench.clock import Clock
    from evalbench.repositories.review_repo import HumanScoreRecord, QueueCandidateRecord
    from evalbench.schemas.benchmark import RubricDimensionDTO


class ReviewRepositoryProtocol(Protocol):
    """Persistence port required by ReviewService."""

    async def create_reviewer(self, payload: ReviewerCreate) -> ReviewerDTO:
        """Create a reviewer."""

    async def list_reviewers(self) -> tuple[ReviewerDTO, ...]:
        """List all reviewers."""

    async def ensure_reviewer_exists(self, reviewer_id: UUID) -> ReviewerDTO:
        """Validate reviewer exists."""

    async def list_error_tags(self) -> tuple[ErrorTagDTO, ...]:
        """List taxonomy error tags."""

    async def get_rubric_for_result(self, run_result_id: UUID) -> tuple[RubricDimensionDTO, ...]:
        """Load rubric dimensions for a run result's benchmark version."""

    async def load_queue_candidates(
        self,
        *,
        benchmark_version_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> tuple[QueueCandidateRecord, ...]:
        """Load candidate results for queue selection."""

    async def submit_review_atomic(
        self,
        req: ReviewSubmitRequest,
        *,
        dimension_passed: dict[str, bool],
        submitted_at: datetime,
    ) -> ReviewDTO:
        """Persist review, tags, and human evaluation rows atomically."""

    async def load_human_scores_for_version(
        self, benchmark_version_id: UUID, *, dimension: str | None = None
    ) -> tuple[HumanScoreRecord, ...]:
        """Load human evaluation rows across a benchmark version."""


def _classify_priority(
    candidate: QueueCandidateRecord,
) -> tuple[int, Literal["needs_second_rater", "rule_human_disagreement", "unreviewed"]]:
    if len(candidate.reviewer_ids) == 1:
        return (0, "needs_second_rater")
    if candidate.has_rule_human_disagreement:
        return (1, "rule_human_disagreement")
    return (2, "unreviewed")


class ReviewService:
    """Manages review queue prioritization, blind filtering, atomic reviews, and kappa/alpha."""

    def __init__(self, *, repo: ReviewRepositoryProtocol, clock: Clock) -> None:
        self._repo = repo
        self._clock = clock

    async def create_reviewer(self, payload: ReviewerCreate) -> ReviewerDTO:
        """Register a human reviewer."""
        return await self._repo.create_reviewer(payload)

    async def list_reviewers(self) -> tuple[ReviewerDTO, ...]:
        """List registered reviewers."""
        return await self._repo.list_reviewers()

    async def list_error_tags(self) -> tuple[ErrorTagDTO, ...]:
        """List active error taxonomy tags."""
        return await self._repo.list_error_tags()

    async def get_review_queue(
        self,
        *,
        reviewer_id: UUID,
        blind: bool = True,
        benchmark_version_id: UUID | None = None,
        run_id: UUID | None = None,
        limit: int = 20,
    ) -> tuple[ReviewQueueItemDTO, ...]:
        """Select prioritized review items not yet reviewed by reviewer_id."""
        if limit < 1 or limit > 200:  # noqa: PLR2004
            raise ValidationDomainError("limit must be between 1 and 200.")
        await self._repo.ensure_reviewer_exists(reviewer_id)
        candidates = await self._repo.load_queue_candidates(
            benchmark_version_id=benchmark_version_id,
            run_id=run_id,
        )
        eligible = [c for c in candidates if reviewer_id not in c.reviewer_ids]
        ranked = sorted(
            eligible,
            key=lambda item: (_classify_priority(item)[0], item.case_key, str(item.run_result_id)),
        )[:limit]

        items: list[ReviewQueueItemDTO] = []
        for candidate in ranked:
            _, reason = _classify_priority(candidate)
            items.append(
                ReviewQueueItemDTO(
                    run_result_id=candidate.run_result_id,
                    run_id=candidate.run_id,
                    benchmark_version_id=candidate.benchmark_version_id,
                    test_case_id=candidate.test_case_id,
                    case_key=candidate.case_key,
                    title=candidate.title,
                    category=candidate.category,
                    prompt_text=candidate.prompt_text,
                    expected_behavior=candidate.expected_behavior,
                    response_text=candidate.response_text,
                    assets=candidate.assets,
                    rubric=candidate.rubric,
                    priority_reason=reason,
                    existing_review_count=len(candidate.reviewer_ids),
                    blind=blind,
                    model_name=None if blind else candidate.model_name,
                    provider=None if blind else candidate.provider,
                )
            )
        return tuple(items)

    async def submit_review(self, req: ReviewSubmitRequest) -> ReviewDTO:
        """Validate dimension scores against rubric and persist review atomically."""
        rubric = await self._repo.get_rubric_for_result(req.run_result_id)
        rubric_by_key = {dim.key: dim for dim in rubric}

        seen_dims: set[str] = set()
        dimension_passed: dict[str, bool] = {}
        for item in req.scores:
            if item.dimension_key in seen_dims:
                raise ValidationDomainError(
                    f"Duplicate score for dimension {item.dimension_key!r}."
                )
            seen_dims.add(item.dimension_key)
            dim = rubric_by_key.get(item.dimension_key)
            if dim is None:
                raise ValidationDomainError(f"Unknown rubric dimension {item.dimension_key!r}.")
            if not (dim.scale_min <= item.score <= dim.scale_max):
                raise ValidationDomainError(
                    f"Score {item.score} for {item.dimension_key!r} outside "
                    f"[{dim.scale_min}, {dim.scale_max}]."
                )
            dimension_passed[item.dimension_key] = item.score >= dim.pass_threshold

        return await self._repo.submit_review_atomic(
            req,
            dimension_passed=dimension_passed,
            submitted_at=self._clock.now(),
        )

    async def get_agreement(
        self, benchmark_version_id: UUID, *, dimension: str | None = None
    ) -> AgreementReportResponse:
        """Compute Cohen's kappa (binary) and Krippendorff's alpha (ordinal) with subset sizes."""
        records = await self._repo.load_human_scores_for_version(
            benchmark_version_id, dimension=dimension
        )
        by_dim: dict[str, list[HumanScoreRecord]] = defaultdict(list)
        for rec in records:
            by_dim[rec.dimension_key].append(rec)

        summaries: list[DimensionAgreementDTO] = []
        for dim_key in sorted(by_dim):
            summaries.append(self._compute_dimension_agreement(dim_key, by_dim[dim_key]))

        return AgreementReportResponse(
            benchmark_version_id=benchmark_version_id,
            dimensions=tuple(summaries),
        )

    def _compute_dimension_agreement(
        self, dimension_key: str, records: list[HumanScoreRecord]
    ) -> DimensionAgreementDTO:
        by_result: dict[UUID, dict[str, HumanScoreRecord]] = defaultdict(dict)
        all_raters: set[str] = set()
        for rec in records:
            by_result[rec.run_result_id][rec.reviewer_id] = rec
            all_raters.add(rec.reviewer_id)

        doubly_reviewed_ids = sorted(
            [rr_id for rr_id, rmap in by_result.items() if len(rmap) >= 2],  # noqa: PLR2004
            key=str,
        )
        rater_list = sorted(all_raters)
        if not doubly_reviewed_ids or len(rater_list) < 2:  # noqa: PLR2004
            return DimensionAgreementDTO(
                dimension_key=dimension_key,
                cohens_kappa=None,
                krippendorffs_alpha=None,
                doubly_reviewed_n=len(doubly_reviewed_ids),
                binary_pairs_n=0,
                ordinal_items_n=0,
                rater_count=len(rater_list),
            )

        matrix: list[list[int | None]] = [
            [
                by_result[rr_id][rater].score if rater in by_result[rr_id] else None
                for rr_id in doubly_reviewed_ids
            ]
            for rater in rater_list
        ]
        alpha_val = krippendorffs_alpha_ordinal(matrix)

        # Pairwise Cohen's kappa on the most active pair of raters with shared doubly-reviewed items
        a_bools, b_bools = self._extract_best_binary_pair(
            by_result, doubly_reviewed_ids, rater_list
        )
        kappa_val = cohens_kappa_binary(a_bools, b_bools)

        return DimensionAgreementDTO(
            dimension_key=dimension_key,
            cohens_kappa=kappa_val,
            krippendorffs_alpha=alpha_val,
            doubly_reviewed_n=len(doubly_reviewed_ids),
            binary_pairs_n=len(a_bools),
            ordinal_items_n=len(doubly_reviewed_ids),
            rater_count=len(rater_list),
        )

    def _extract_best_binary_pair(
        self,
        by_result: dict[UUID, dict[str, HumanScoreRecord]],
        result_ids: list[UUID],
        raters: list[str],
    ) -> tuple[list[bool], list[bool]]:
        best_a: list[bool] = []
        best_b: list[bool] = []
        for idx, r1 in enumerate(raters):
            for r2 in raters[idx + 1 :]:
                pair_a: list[bool] = []
                pair_b: list[bool] = []
                for rr_id in result_ids:
                    rmap = by_result[rr_id]
                    if r1 in rmap and r2 in rmap:
                        pair_a.append(rmap[r1].passed)
                        pair_b.append(rmap[r2].passed)
                if len(pair_a) > len(best_a):
                    best_a, best_b = pair_a, pair_b
        return best_a, best_b
