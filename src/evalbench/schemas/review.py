"""Pydantic DTO schemas for human reviews, error taxonomy tags, and agreement metrics."""

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from evalbench.schemas.benchmark import RubricDimensionDTO, TestCaseAssetDTO


class ReviewerRole(StrEnum):
    """Role assigned to a human reviewer account."""

    REVIEWER = "reviewer"
    ADMIN = "admin"


class ReviewSeverity(StrEnum):
    """Severity rating for an observed model failure."""

    NONE = "none"
    MINOR = "minor"
    MAJOR = "major"
    CRITICAL = "critical"


class ReviewerCreate(BaseModel):
    """Request payload for creating a reviewer."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    display_name: str
    email: str
    role: ReviewerRole = ReviewerRole.REVIEWER

    @field_validator("display_name", "email")
    @classmethod
    def _validate_non_empty(cls, value: str, info: object) -> str:
        cleaned = value.strip()
        if not cleaned:
            field_name = str(getattr(info, "field_name", "field"))
            msg = f"{field_name} must not be empty"
            raise ValueError(msg)
        return cleaned


class ReviewerDTO(BaseModel):
    """Persisted reviewer DTO."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    display_name: str
    email: str
    role: ReviewerRole
    created_at: datetime


class ErrorTagDTO(BaseModel):
    """Error taxonomy tag DTO."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    taxonomy_version: str
    key: str
    name: str
    description: str


class ReviewDimensionScoreInput(BaseModel):
    """Single dimension score submitted as part of a human review."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension_key: str
    score: int


class ReviewSubmitRequest(BaseModel):
    """Request payload for `POST /api/v1/reviews`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_result_id: UUID
    reviewer_id: UUID
    blind: bool = True
    scores: tuple[ReviewDimensionScoreInput, ...] = Field(..., min_length=1)
    severity: ReviewSeverity
    error_tags: tuple[str, ...] = ()
    rationale: str
    time_spent_seconds: int = Field(..., ge=0)

    @field_validator("rationale")
    @classmethod
    def _validate_rationale(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            msg = "rationale must not be empty"
            raise ValueError(msg)
        return cleaned


class ReviewDTO(BaseModel):
    """Persisted human review DTO."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    run_result_id: UUID
    reviewer_id: UUID
    severity: ReviewSeverity
    rationale: str
    time_spent_seconds: int
    blind: bool
    submitted_at: datetime
    error_tags: tuple[str, ...]
    scores: tuple[ReviewDimensionScoreInput, ...]


class ReviewQueueItemDTO(BaseModel):
    """Queue item returned to human reviewers (model/provider stripped when blind=True)."""

    model_config = ConfigDict(frozen=True)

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
    priority_reason: Literal["needs_second_rater", "rule_human_disagreement", "unreviewed"]
    existing_review_count: int
    blind: bool
    model_name: str | None = None
    provider: str | None = None


class DimensionAgreementDTO(BaseModel):
    """Inter-rater agreement statistics for one rubric dimension."""

    model_config = ConfigDict(frozen=True)

    dimension_key: str
    cohens_kappa: float | None
    krippendorffs_alpha: float | None
    doubly_reviewed_n: int
    binary_pairs_n: int
    ordinal_items_n: int
    rater_count: int


class AgreementReportResponse(BaseModel):
    """Agreement report returned by `GET /api/v1/agreement`."""

    model_config = ConfigDict(frozen=True)

    benchmark_version_id: UUID
    dimensions: tuple[DimensionAgreementDTO, ...]
