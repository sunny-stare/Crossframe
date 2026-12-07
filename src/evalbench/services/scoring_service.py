"""Business logic for automated scoring and aggregate run summaries."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from evalbench.adapters.registry import SecretResolver, build_adapter
from evalbench.errors import ValidationDomainError
from evalbench.evaluators.registry import build_evaluators
from evalbench.metrics.cost_summary import compute_cost_summary
from evalbench.metrics.failure_frequency import compute_failure_frequency
from evalbench.metrics.pass_rate import compute_pass_rates
from evalbench.metrics.percentile import compute_percentile
from evalbench.schemas.evaluation import (
    DimensionPassRateSummary,
    EvaluationCreateDTO,
    EvaluationDTO,
    EvaluatorType,
    LatencySummary,
    RunCostSummary,
    RunSummaryResponse,
    ScoreRunRequest,
    ScoreRunResponse,
)
from evalbench.schemas.run import ModelConfigDTO, RunDTO, RunResultDTO, RunResultStatus

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from evalbench.adapters.base import ModelAdapter
    from evalbench.schemas.benchmark import RubricDimensionDTO, TestCaseDTO
    from evalbench.storage.assets import AssetStore


class EvaluationRepositoryProtocol(Protocol):
    """Persistence port required by ScoringService."""

    async def load_scoring_context(
        self, run_id: UUID
    ) -> tuple[
        RunDTO,
        tuple[TestCaseDTO, ...],
        tuple[RunResultDTO, ...],
        tuple[RubricDimensionDTO, ...],
    ]:
        """Load run, cases, results, and rubric dimensions."""

    async def get_model_config(self, config_id: UUID) -> ModelConfigDTO:
        """Fetch judge ModelConfig by ID."""

    async def upsert_evaluations(
        self, items: Sequence[EvaluationCreateDTO]
    ) -> tuple[EvaluationDTO, ...]:
        """Persist evaluation scores idempotently."""

    async def list_evaluations_for_run(self, run_id: UUID) -> tuple[EvaluationDTO, ...]:
        """Fetch all evaluations belonging to a run."""


class ScoringService:
    """Runs deterministic/LLM evaluators and computes pure aggregate metrics."""

    def __init__(
        self,
        *,
        repo: EvaluationRepositoryProtocol,
        asset_store: AssetStore,
        secret_resolver: SecretResolver,
        judge_adapter_override: ModelAdapter | None = None,
    ) -> None:
        self._repo = repo
        self._asset_store = asset_store
        self._secret_resolver = secret_resolver
        self._judge_adapter_override = judge_adapter_override

    async def score_run(self, run_id: UUID, req: ScoreRunRequest | None = None) -> ScoreRunResponse:
        """Score all results in a run idempotently across active evaluators."""
        request = req or ScoreRunRequest()
        _run, cases, results, rubric = await self._repo.load_scoring_context(run_id)
        cases_by_id = {case.id: case for case in cases}
        rubric_by_key = {dim.key: dim for dim in rubric}

        judge_adapter, judge_model_id = await self._resolve_judge(request)
        evaluators = build_evaluators(
            enable_llm_judge=request.enable_llm_judge,
            judge_adapter=judge_adapter,
            judge_model_id=judge_model_id,
        )

        to_persist: list[EvaluationCreateDTO] = []
        for result in results:
            case = cases_by_id.get(result.test_case_id)
            if case is None:
                continue
            for evaluator in evaluators:
                produced = await evaluator.evaluate(case, result, rubric_by_key)
                to_persist.extend(produced)

        written = await self._repo.upsert_evaluations(to_persist)
        types_used = tuple(
            sorted({item.evaluator_type for item in written}, key=lambda item: item.value)
        )
        return ScoreRunResponse(
            run_id=run_id,
            scored_results=len(results),
            evaluations_written=len(written),
            evaluator_types_used=types_used,
        )

    async def summarize_run(self, run_id: UUID) -> RunSummaryResponse:
        """Compute aggregate pass rates, latency percentiles, cost, and failure counts."""
        run, _cases, results, _rubric = await self._repo.load_scoring_context(run_id)
        evaluations = await self._repo.list_evaluations_for_run(run_id)

        pass_buckets = compute_pass_rates(
            [(ev.dimension_key, ev.evaluator_type.value, ev.passed) for ev in evaluations]
        )
        pass_rate_dtos = tuple(
            DimensionPassRateSummary(
                dimension_key=bucket.dimension_key,
                evaluator_type=EvaluatorType(bucket.evaluator_type),
                passed=bucket.passed,
                scored=bucket.scored,
                pass_rate=bucket.pass_rate,
            )
            for bucket in pass_buckets
        )

        ok_latencies = [
            r.latency_ms
            for r in results
            if r.status == RunResultStatus.OK and r.latency_ms is not None
        ]
        latency_summary = LatencySummary(
            p50_ms=compute_percentile(ok_latencies, 50.0),
            p95_ms=compute_percentile(ok_latencies, 95.0),
            count=len(ok_latencies),
        )

        cost_agg = compute_cost_summary([r.cost_usd for r in results])
        cost_summary = RunCostSummary(
            total_cost_usd=cost_agg.total_cost_usd,
            cost_per_case_usd=cost_agg.cost_per_case_usd,
            cases_with_cost=cost_agg.cases_with_cost,
        )
        status_counts, failures = compute_failure_frequency(
            [r.status.value for r in results],
            ok_status=RunResultStatus.OK.value,
        )

        return RunSummaryResponse(
            run_id=run.id,
            benchmark_version_id=run.benchmark_version_id,
            total_cases=run.total_cases,
            scored_results=len(results),
            status_counts=status_counts,
            pass_rate_by_dimension=pass_rate_dtos,
            latency=latency_summary,
            cost=cost_summary,
            failure_frequencies=failures,
        )

    async def _resolve_judge(self, req: ScoreRunRequest) -> tuple[ModelAdapter | None, str | None]:
        if not req.enable_llm_judge:
            return None, None
        if self._judge_adapter_override is not None:
            return self._judge_adapter_override, self._judge_adapter_override.name
        if req.judge_model_config_id is None:
            raise ValidationDomainError(
                "judge_model_config_id is required when enable_llm_judge is true."
            )
        cfg = await self._repo.get_model_config(req.judge_model_config_id)
        adapter = build_adapter(
            provider=cfg.provider,
            model_id=cfg.model_id,
            base_url=cfg.params.base_url,
            api_key_env=cfg.params.api_key_env,
            asset_store=self._asset_store,
            secret_resolver=self._secret_resolver,
        )
        return adapter, cfg.model_id
