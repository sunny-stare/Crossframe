"""Business logic for paired run comparisons, regressions, and failure clustering."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Protocol

from evalbench.errors import ConflictError, ValidationDomainError
from evalbench.metrics.clustering import cluster_error_tags, cluster_rationales_tfidf
from evalbench.metrics.comparison import (
    PairedObservation,
    compute_evaluator_disagreement,
    compute_paired_dimension_stats,
    evaluate_regression_thresholds,
)
from evalbench.repositories.comparison_repo import (
    ComparisonFindingCreate,
    RunComparisonContext,
    RunEvaluationRecord,
)
from evalbench.schemas.comparison import (
    ComparisonCreateRequest,
    ComparisonDTO,
    ComparisonSummaryPayload,
    DimensionComparisonSummary,
    EvaluatorBasis,
    EvaluatorDisagreementDTO,
    FindingKind,
    PaginatedComparisons,
    PaginatedFindings,
    RationaleClusterDTO,
    RegressionGateResult,
    TagClusterDTO,
)
from evalbench.schemas.evaluation import EvaluatorType

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from pydantic import JsonValue


class ComparisonRepositoryProtocol(Protocol):
    """Persistence port required by ComparisonService."""

    async def load_run_context(self, run_id: UUID) -> RunComparisonContext:
        """Load run metadata, evaluations, and reviews."""

    async def get_by_runs(
        self, baseline_run_id: UUID, candidate_run_id: UUID
    ) -> ComparisonDTO | None:
        """Return existing comparison for a run pair if already persisted."""

    async def create_comparison(
        self,
        *,
        baseline_run_id: UUID,
        candidate_run_id: UUID,
        summary: ComparisonSummaryPayload,
        findings: Sequence[ComparisonFindingCreate],
        audit_payload: dict[str, JsonValue],
    ) -> ComparisonDTO:
        """Persist comparison, findings, and audit log atomically."""

    async def get_comparison(self, comparison_id: UUID) -> ComparisonDTO:
        """Fetch persisted comparison by ID."""

    async def list_comparisons(self, *, limit: int, cursor: str | None) -> PaginatedComparisons:
        """List comparisons newest-first."""

    async def list_findings(
        self,
        comparison_id: UUID,
        *,
        kind: FindingKind | None = None,
        dimension_key: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> PaginatedFindings:
        """List findings for a comparison."""


def _aggregate_records(records: Sequence[RunEvaluationRecord]) -> tuple[str, int, bool]:
    case_key = records[0].case_key
    avg_score = round(sum(r.score for r in records) / len(records))
    passed = (sum(1 for r in records if r.passed) * 2) >= len(records)
    return case_key, int(avg_score), passed


def _select_basis_scores(
    evaluations: Sequence[RunEvaluationRecord],
    basis: EvaluatorBasis,
) -> dict[tuple[UUID, str], tuple[str, int, bool]]:
    grouped: dict[tuple[UUID, str], dict[EvaluatorType, list[RunEvaluationRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for ev in evaluations:
        grouped[(ev.test_case_id, ev.dimension_key)][ev.evaluator_type].append(ev)

    selected: dict[tuple[UUID, str], tuple[str, int, bool]] = {}
    for key, by_type in grouped.items():
        chosen: list[RunEvaluationRecord] = []
        if basis == EvaluatorBasis.RULE:
            chosen = by_type.get(EvaluatorType.RULE, [])
        elif basis == EvaluatorBasis.HUMAN:
            chosen = by_type.get(EvaluatorType.HUMAN, [])
        else:
            chosen = by_type.get(EvaluatorType.HUMAN) or by_type.get(EvaluatorType.RULE, [])
        if chosen:
            selected[key] = _aggregate_records(chosen)
    return selected


def _collect_disagreement_pairs(
    *contexts: RunComparisonContext,
) -> list[tuple[str, int, bool, int, bool]]:
    by_result_dim: dict[tuple[UUID, str], dict[EvaluatorType, list[RunEvaluationRecord]]] = (
        defaultdict(lambda: defaultdict(list))
    )
    for ctx in contexts:
        for ev in ctx.evaluations:
            by_result_dim[(ev.run_result_id, ev.dimension_key)][ev.evaluator_type].append(ev)

    pairs: list[tuple[str, int, bool, int, bool]] = []
    for (_rr_id, dim_key), by_type in sorted(by_result_dim.items()):
        human_recs = by_type.get(EvaluatorType.HUMAN)
        auto_recs = by_type.get(EvaluatorType.RULE) or by_type.get(EvaluatorType.LLM_JUDGE)
        if not human_recs or not auto_recs:
            continue
        _ck1, h_score, h_pass = _aggregate_records(human_recs)
        _ck2, a_score, a_pass = _aggregate_records(auto_recs)
        pairs.append((dim_key, h_score, h_pass, a_score, a_pass))
    return pairs


def _classify_delta(delta: int) -> FindingKind:
    if delta < 0:
        return FindingKind.REGRESSED
    if delta > 0:
        return FindingKind.IMPROVED
    return FindingKind.UNCHANGED


def _build_findings_and_observations(
    baseline_scores: dict[tuple[UUID, str], tuple[str, int, bool]],
    candidate_scores: dict[tuple[UUID, str], tuple[str, int, bool]],
    basis: EvaluatorBasis,
) -> tuple[list[ComparisonFindingCreate], list[PairedObservation]]:
    findings: list[ComparisonFindingCreate] = []
    observations: list[PairedObservation] = []

    shared_keys = sorted(
        set(baseline_scores).intersection(candidate_scores),
        key=lambda item: (baseline_scores[item][0], item[1]),
    )
    for case_id, dim_key in shared_keys:
        case_key, b_score, b_pass = baseline_scores[(case_id, dim_key)]
        _ck, c_score, c_pass = candidate_scores[(case_id, dim_key)]
        delta = c_score - b_score
        findings.append(
            ComparisonFindingCreate(
                test_case_id=case_id,
                case_key=case_key,
                dimension_key=dim_key,
                baseline_score=b_score,
                candidate_score=c_score,
                delta=delta,
                kind=_classify_delta(delta),
                evaluator_basis=basis,
            )
        )
        observations.append(
            PairedObservation(
                dimension_key=dim_key,
                baseline_score=b_score,
                candidate_score=c_score,
                baseline_passed=b_pass,
                candidate_passed=c_pass,
            )
        )
    return findings, observations


def _build_summary(
    *,
    basis: EvaluatorBasis,
    findings: Sequence[ComparisonFindingCreate],
    observations: Sequence[PairedObservation],
    baseline_ctx: RunComparisonContext,
    candidate_ctx: RunComparisonContext,
) -> ComparisonSummaryPayload:
    dim_stats = compute_paired_dimension_stats(observations)
    disagreement = compute_evaluator_disagreement(
        _collect_disagreement_pairs(baseline_ctx, candidate_ctx)
    )
    all_reviews = (*baseline_ctx.reviews, *candidate_ctx.reviews)
    tag_clusters = cluster_error_tags([tag for rev in all_reviews for tag in rev.error_tags])
    rationale_clusters = cluster_rationales_tfidf([rev.rationale for rev in all_reviews])
    return ComparisonSummaryPayload(
        paired_cases=len({f.test_case_id for f in findings}),
        evaluator_basis=basis,
        dimensions=tuple(
            DimensionComparisonSummary(
                dimension_key=d.dimension_key,
                evaluator_basis=basis,
                paired_n=d.paired_n,
                baseline_mean=d.baseline_mean,
                candidate_mean=d.candidate_mean,
                mean_delta=d.mean_delta,
                baseline_pass_rate=d.baseline_pass_rate,
                candidate_pass_rate=d.candidate_pass_rate,
                regressed_count=d.regressed_count,
                improved_count=d.improved_count,
                unchanged_count=d.unchanged_count,
                mcnemar_p_value=d.mcnemar_p_value,
                wilcoxon_p_value=d.wilcoxon_p_value,
            )
            for d in dim_stats
        ),
        human_vs_auto_disagreement=tuple(
            EvaluatorDisagreementDTO(
                dimension_key=item.dimension_key,
                paired_n=item.paired_n,
                disagreement_count=item.disagreement_count,
                disagreement_rate=item.disagreement_rate,
                mean_abs_score_delta=item.mean_abs_score_delta,
            )
            for item in disagreement
        ),
        tag_clusters=tuple(TagClusterDTO(tag_key=t.tag_key, count=t.count) for t in tag_clusters),
        rationale_clusters=tuple(
            RationaleClusterDTO(
                cluster_id=c.cluster_id,
                top_terms=c.top_terms,
                count=c.count,
                sample_rationales=c.sample_rationales,
            )
            for c in rationale_clusters
        ),
    )


class ComparisonService:
    """Computes paired comparisons, significance tests, disagreements, and failure clusters."""

    def __init__(self, repo: ComparisonRepositoryProtocol) -> None:
        self._repo = repo

    async def create_comparison(self, req: ComparisonCreateRequest) -> ComparisonDTO:
        """Compute and persist paired baseline-vs-candidate comparison (422 if versions differ)."""
        if req.baseline_run_id == req.candidate_run_id:
            raise ValidationDomainError("baseline_run_id and candidate_run_id must be distinct.")

        baseline_ctx = await self._repo.load_run_context(req.baseline_run_id)
        candidate_ctx = await self._repo.load_run_context(req.candidate_run_id)
        if baseline_ctx.run.benchmark_version_id != candidate_ctx.run.benchmark_version_id:
            raise ValidationDomainError(
                "Cannot compare runs from different benchmark versions: "
                f"{baseline_ctx.run.benchmark_version_id} != "
                f"{candidate_ctx.run.benchmark_version_id}."
            )

        existing = await self._repo.get_by_runs(req.baseline_run_id, req.candidate_run_id)
        if existing is not None:
            if existing.summary.evaluator_basis == req.evaluator_basis:
                return existing
            raise ConflictError(
                "Comparison already exists for this run pair with evaluator_basis="
                f"'{existing.summary.evaluator_basis.value}'."
            )

        b_scores = _select_basis_scores(baseline_ctx.evaluations, req.evaluator_basis)
        c_scores = _select_basis_scores(candidate_ctx.evaluations, req.evaluator_basis)
        findings, observations = _build_findings_and_observations(
            b_scores, c_scores, req.evaluator_basis
        )
        summary = _build_summary(
            basis=req.evaluator_basis,
            findings=findings,
            observations=observations,
            baseline_ctx=baseline_ctx,
            candidate_ctx=candidate_ctx,
        )
        audit_payload: dict[str, JsonValue] = {
            "baseline_run_id": str(req.baseline_run_id),
            "candidate_run_id": str(req.candidate_run_id),
            "evaluator_basis": req.evaluator_basis.value,
            "paired_cases": summary.paired_cases,
            "findings_count": len(findings),
        }
        return await self._repo.create_comparison(
            baseline_run_id=req.baseline_run_id,
            candidate_run_id=req.candidate_run_id,
            summary=summary,
            findings=findings,
            audit_payload=audit_payload,
        )

    async def get_comparison(self, comparison_id: UUID) -> ComparisonDTO:
        """Return comparison header and summary."""
        return await self._repo.get_comparison(comparison_id)

    async def list_comparisons(
        self, *, limit: int = 50, cursor: str | None = None
    ) -> PaginatedComparisons:
        """List persisted comparisons newest-first."""
        return await self._repo.list_comparisons(limit=limit, cursor=cursor)

    async def list_findings(
        self,
        comparison_id: UUID,
        *,
        kind: FindingKind | None = None,
        dimension_key: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> PaginatedFindings:
        """Return cursor-paginated findings for a comparison."""
        return await self._repo.list_findings(
            comparison_id,
            kind=kind,
            dimension_key=dimension_key,
            limit=limit,
            cursor=cursor,
        )

    async def check_regression(
        self,
        req: ComparisonCreateRequest,
        *,
        max_regressions: int | None = None,
        max_pass_rate_drop: float | None = None,
    ) -> RegressionGateResult:
        """Compare candidate against baseline and evaluate configured regression thresholds."""
        comparison = await self.create_comparison(req)
        rows = [
            (
                d.dimension_key,
                d.regressed_count,
                d.baseline_pass_rate,
                d.candidate_pass_rate,
            )
            for d in comparison.summary.dimensions
        ]
        passed, regressed_total, max_drop, breaches = evaluate_regression_thresholds(
            rows,
            max_regressions=max_regressions,
            max_pass_rate_drop=max_pass_rate_drop,
        )
        return RegressionGateResult(
            passed=passed,
            comparison_id=comparison.id,
            regressed_total=regressed_total,
            max_pass_rate_drop=max_drop,
            breaches=breaches,
        )
