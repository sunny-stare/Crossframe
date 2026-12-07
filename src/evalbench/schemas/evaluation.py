"""Pydantic DTO schemas for automated scoring and run aggregate summaries."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class EvaluatorType(StrEnum):
    """Origin of an evaluation score."""

    RULE = "rule"
    LLM_JUDGE = "llm_judge"
    HUMAN = "human"


class EvaluationCreateDTO(BaseModel):
    """Input DTO for persisting one dimension evaluation row."""

    model_config = ConfigDict(frozen=True)

    run_result_id: UUID
    dimension_key: str
    evaluator_type: EvaluatorType
    evaluator_id: str
    score: int
    passed: bool
    rationale: str | None = None


class EvaluationDTO(EvaluationCreateDTO):
    """Persisted evaluation row DTO."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    created_at: datetime


class ScoreRunRequest(BaseModel):
    """Request payload for `POST /api/v1/runs/{run_id}/score`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enable_llm_judge: bool = False
    judge_model_config_id: UUID | None = None


class ScoreRunResponse(BaseModel):
    """Result summary returned after scoring a run."""

    model_config = ConfigDict(frozen=True)

    run_id: UUID
    scored_results: int
    evaluations_written: int
    evaluator_types_used: tuple[EvaluatorType, ...]


class DimensionPassRateSummary(BaseModel):
    """Aggregated pass rate grouped by dimension and evaluator type."""

    model_config = ConfigDict(frozen=True)

    dimension_key: str
    evaluator_type: EvaluatorType
    passed: int
    scored: int
    pass_rate: float


class LatencySummary(BaseModel):
    """Latency percentiles over ok results."""

    model_config = ConfigDict(frozen=True)

    p50_ms: float | None
    p95_ms: float | None
    count: int


class RunCostSummary(BaseModel):
    """Aggregated USD cost metrics across a run."""

    model_config = ConfigDict(frozen=True)

    total_cost_usd: Decimal
    cost_per_case_usd: Decimal | None
    cases_with_cost: int


class RunSummaryResponse(BaseModel):
    """Aggregate summary payload returned by `GET /api/v1/runs/{run_id}/summary`."""

    model_config = ConfigDict(frozen=True)

    run_id: UUID
    benchmark_version_id: UUID
    total_cases: int
    scored_results: int
    status_counts: dict[str, int] = Field(default_factory=dict)
    pass_rate_by_dimension: tuple[DimensionPassRateSummary, ...]
    latency: LatencySummary
    cost: RunCostSummary
    failure_frequencies: dict[str, int] = Field(default_factory=dict)
