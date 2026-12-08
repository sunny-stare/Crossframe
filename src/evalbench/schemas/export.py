"""Pydantic DTO schemas matching JSON and CSV export contracts (ARCHITECTURE §6.1)."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from evalbench.schemas.comparison import ComparisonFindingDTO, ComparisonSummaryPayload
from evalbench.schemas.run import ModelParams


class ExportFormat(StrEnum):
    """Supported report export formats."""

    JSON = "json"
    CSV = "csv"


class ExportModelInfo(BaseModel):
    """Model metadata block inside run export."""

    model_config = ConfigDict(frozen=True)

    provider: str
    model_id: str
    params: ModelParams


class ExportBenchmarkInfo(BaseModel):
    """Benchmark version block inside run export."""

    model_config = ConfigDict(frozen=True)

    slug: str
    version: str
    content_hash: str | None


class ExportRunHeader(BaseModel):
    """Run provenance block inside run export."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    model: ExportModelInfo
    benchmark: ExportBenchmarkInfo
    git_sha: str | None
    started_at: datetime | None
    finished_at: datetime | None


class ExportLatencySummary(BaseModel):
    """Latency percentile block inside run export."""

    model_config = ConfigDict(frozen=True)

    p50: float | None
    p95: float | None


class ExportDimensionPassSummary(BaseModel):
    """Per-dimension pass rate split by evaluator type inside run export."""

    model_config = ConfigDict(frozen=True)

    rule: float | None = None
    llm_judge: float | None = None
    human: float | None = None
    n: int


class ExportRunSummary(BaseModel):
    """Summary block inside run export."""

    model_config = ConfigDict(frozen=True)

    cases: int
    errors: int
    latency_ms: ExportLatencySummary
    cost_usd: Decimal
    pass_rate_by_dimension: dict[str, ExportDimensionPassSummary]


class ExportScoreItem(BaseModel):
    """Single score entry inside a run export result."""

    model_config = ConfigDict(frozen=True)

    dimension_key: str
    evaluator_type: str
    evaluator_id: str
    score: int
    passed: bool
    rationale: str | None


class ExportReviewItem(BaseModel):
    """Single human review entry inside a run export result."""

    model_config = ConfigDict(frozen=True)

    reviewer_id: UUID
    severity: str
    rationale: str
    time_spent_seconds: int
    blind: bool
    error_tags: tuple[str, ...]


class ExportResultRow(BaseModel):
    """Per-case record inside run export."""

    model_config = ConfigDict(frozen=True)

    case_key: str
    status: str
    prompt: str
    response: str | None
    scores: tuple[ExportScoreItem, ...]
    reviews: tuple[ExportReviewItem, ...]


class RunExportPayload(BaseModel):
    """Complete JSON export contract for `GET /api/v1/runs/{id}/export?format=json`."""

    model_config = ConfigDict(frozen=True)

    run: ExportRunHeader
    summary: ExportRunSummary
    results: tuple[ExportResultRow, ...]


class ExportComparisonHeader(BaseModel):
    """Comparison header inside comparison export."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    baseline_run_id: UUID
    candidate_run_id: UUID
    created_at: datetime


class ComparisonExportPayload(BaseModel):
    """Complete JSON export contract for `GET /api/v1/comparisons/{id}/export?format=json`."""

    model_config = ConfigDict(frozen=True)

    comparison: ExportComparisonHeader
    summary: ComparisonSummaryPayload
    findings: tuple[ComparisonFindingDTO, ...]
