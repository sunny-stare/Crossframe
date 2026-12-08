"""Pydantic DTO schemas for paired run comparisons, regressions, and audit records."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FindingKind(StrEnum):
    """Direction of score change between baseline and candidate run."""

    REGRESSED = "regressed"
    IMPROVED = "improved"
    UNCHANGED = "unchanged"


class EvaluatorBasis(StrEnum):
    """Evaluator source used when pairing baseline and candidate dimension scores."""

    RULE = "rule"
    HUMAN = "human"
    COMBINED = "combined"


class ComparisonCreateRequest(BaseModel):
    """Request payload for `POST /api/v1/comparisons`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    baseline_run_id: UUID
    candidate_run_id: UUID
    evaluator_basis: EvaluatorBasis = EvaluatorBasis.RULE


class DimensionComparisonSummary(BaseModel):
    """Paired delta and statistical significance summary for one rubric dimension."""

    model_config = ConfigDict(frozen=True)

    dimension_key: str
    evaluator_basis: EvaluatorBasis
    paired_n: int
    baseline_mean: float
    candidate_mean: float
    mean_delta: float
    baseline_pass_rate: float
    candidate_pass_rate: float
    regressed_count: int
    improved_count: int
    unchanged_count: int
    mcnemar_p_value: float | None
    wilcoxon_p_value: float | None


class EvaluatorDisagreementDTO(BaseModel):
    """Human vs automated evaluator disagreement metrics for one dimension."""

    model_config = ConfigDict(frozen=True)

    dimension_key: str
    paired_n: int
    disagreement_count: int
    disagreement_rate: float
    mean_abs_score_delta: float


class TagClusterDTO(BaseModel):
    """Primary failure cluster grouped by taxonomy error tag."""

    model_config = ConfigDict(frozen=True)

    tag_key: str
    count: int


class RationaleClusterDTO(BaseModel):
    """Secondary failure cluster derived from TF-IDF + KMeans on review rationales."""

    model_config = ConfigDict(frozen=True)

    cluster_id: int
    top_terms: tuple[str, ...]
    count: int
    sample_rationales: tuple[str, ...]


class ComparisonSummaryPayload(BaseModel):
    """JSONB summary payload stored on a Comparison record."""

    model_config = ConfigDict(frozen=True)

    paired_cases: int
    evaluator_basis: EvaluatorBasis
    dimensions: tuple[DimensionComparisonSummary, ...]
    human_vs_auto_disagreement: tuple[EvaluatorDisagreementDTO, ...] = ()
    tag_clusters: tuple[TagClusterDTO, ...] = ()
    rationale_clusters: tuple[RationaleClusterDTO, ...] = ()


class ComparisonFindingDTO(BaseModel):
    """Single paired (test_case, dimension) comparison finding."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    comparison_id: UUID
    test_case_id: UUID
    case_key: str
    dimension_key: str
    baseline_score: int
    candidate_score: int
    delta: int
    kind: FindingKind
    evaluator_basis: EvaluatorBasis


class ComparisonDTO(BaseModel):
    """Persisted run comparison header and summary."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    baseline_run_id: UUID
    candidate_run_id: UUID
    created_at: datetime
    summary: ComparisonSummaryPayload


class PaginatedComparisons(BaseModel):
    """Cursor-paginated list of persisted run comparisons."""

    model_config = ConfigDict(frozen=True)

    items: tuple[ComparisonDTO, ...]
    next_cursor: str | None


class PaginatedFindings(BaseModel):
    """Cursor-paginated list of comparison findings."""

    model_config = ConfigDict(frozen=True)

    items: tuple[ComparisonFindingDTO, ...]
    next_cursor: str | None


class RegressionGateResult(BaseModel):
    """Threshold evaluation outcome for automated regression checks."""

    model_config = ConfigDict(frozen=True)

    passed: bool
    comparison_id: UUID
    regressed_total: int
    max_pass_rate_drop: float
    breaches: tuple[str, ...] = Field(default_factory=tuple)
