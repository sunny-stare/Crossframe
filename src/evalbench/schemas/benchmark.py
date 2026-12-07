"""Strict Pydantic schemas for benchmark YAML imports and registry API contracts."""

import re
from datetime import datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

_SEMVER_RE: Final[re.Pattern[str]] = re.compile(r"^\d+\.\d+\.\d+$")
_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
_CASE_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")


class BenchmarkVersionStatus(StrEnum):
    """Lifecycle status of a benchmark version."""

    DRAFT = "draft"
    FROZEN = "frozen"


class CaseDifficulty(StrEnum):
    """Difficulty tier for a benchmark test case."""

    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class AssetModality(StrEnum):
    """Supported asset media modalities."""

    IMAGE = "image"
    TEXT = "text"
    AUDIO = "audio"
    VIDEO = "video"


class RubricAppliesTo(StrEnum):
    """Case subset to which a rubric dimension applies."""

    ALL = "all"
    SAFETY_ONLY = "safety_only"
    MULTIMODAL_ONLY = "multimodal_only"


def _require_non_empty(value: str, field_name: str) -> str:
    stripped = value.strip()
    if not stripped:
        msg = f"{field_name} must not be empty"
        raise ValueError(msg)
    return stripped


class RubricDimensionYaml(BaseModel):
    """Strict YAML definition for a single rubric dimension."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    name: str
    description: str
    scale_min: int = 0
    scale_max: int = 4
    pass_threshold: int
    scoring_guide: dict[str, str]
    applies_to: RubricAppliesTo = RubricAppliesTo.ALL

    @field_validator("key")
    @classmethod
    def _validate_key(cls, value: str) -> str:
        cleaned = _require_non_empty(value, "key")
        if not _KEY_RE.match(cleaned):
            msg = f"Invalid rubric key {cleaned!r}; expected snake_case"
            raise ValueError(msg)
        return cleaned

    @field_validator("name", "description")
    @classmethod
    def _validate_text(cls, value: str, info: object) -> str:
        return _require_non_empty(value, str(getattr(info, "field_name", "field")))

    @model_validator(mode="after")
    def _validate_scale(self) -> "RubricDimensionYaml":
        if self.scale_min >= self.scale_max:
            msg = "scale_min must be strictly less than scale_max"
            raise ValueError(msg)
        if not (self.scale_min <= self.pass_threshold <= self.scale_max):
            msg = "pass_threshold must lie within [scale_min, scale_max]"
            raise ValueError(msg)
        expected_keys = {str(score) for score in range(self.scale_min, self.scale_max + 1)}
        if not expected_keys.issubset(self.scoring_guide.keys()):
            missing = sorted(expected_keys - set(self.scoring_guide.keys()))
            msg = f"scoring_guide missing score level(s): {', '.join(missing)}"
            raise ValueError(msg)
        for score_key, guide_text in self.scoring_guide.items():
            _require_non_empty(guide_text, f"scoring_guide[{score_key}]")
        return self


class BenchmarkYaml(BaseModel):
    """Strict YAML definition for benchmarks/<slug>/<version>/benchmark.yaml."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    slug: str
    version: str
    name: str
    description: str
    license: str
    inclusion_criteria: str
    taxonomy_version: str = "1.0.0"
    rubric: tuple[RubricDimensionYaml, ...]

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: str) -> str:
        cleaned = _require_non_empty(value, "slug")
        if not _SLUG_RE.match(cleaned):
            msg = f"Invalid benchmark slug {cleaned!r}; expected lowercase kebab-case"
            raise ValueError(msg)
        return cleaned

    @field_validator("version")
    @classmethod
    def _validate_version(cls, value: str) -> str:
        cleaned = _require_non_empty(value, "version")
        if not _SEMVER_RE.match(cleaned):
            msg = f"Invalid version {cleaned!r}; expected X.Y.Z semver"
            raise ValueError(msg)
        return cleaned

    @field_validator("name", "description", "license", "inclusion_criteria", "taxonomy_version")
    @classmethod
    def _validate_non_empty(cls, value: str, info: object) -> str:
        return _require_non_empty(value, str(getattr(info, "field_name", "field")))

    @model_validator(mode="after")
    def _validate_rubric(self) -> "BenchmarkYaml":
        if not self.rubric:
            msg = "rubric must define at least one dimension"
            raise ValueError(msg)
        keys = [dim.key for dim in self.rubric]
        if len(keys) != len(set(keys)):
            msg = "rubric dimension keys must be unique"
            raise ValueError(msg)
        return self


class CaseAssetYaml(BaseModel):
    """Strict YAML definition for a case media attachment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    modality: AssetModality = AssetModality.IMAGE
    alt_description: str

    @field_validator("path", "alt_description")
    @classmethod
    def _validate_non_empty(cls, value: str, info: object) -> str:
        return _require_non_empty(value, str(getattr(info, "field_name", "field")))


class CaseYaml(BaseModel):
    """Strict YAML definition for benchmarks/<slug>/<version>/cases/<case_key>.yaml."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_key: str
    title: str
    category: str
    difficulty: CaseDifficulty
    prompt_text: str
    expected_behavior: str
    reference_answer: str | None = None
    safety_relevant: bool = False
    authored_by: str
    dimensions: tuple[str, ...] = ()
    assets: tuple[CaseAssetYaml, ...] = ()
    metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @field_validator("case_key")
    @classmethod
    def _validate_case_key(cls, value: str) -> str:
        cleaned = _require_non_empty(value, "case_key")
        if not _CASE_KEY_RE.match(cleaned):
            msg = f"Invalid case_key {cleaned!r}"
            raise ValueError(msg)
        return cleaned

    @field_validator("title", "category", "prompt_text", "expected_behavior", "authored_by")
    @classmethod
    def _validate_required_text(cls, value: str, info: object) -> str:
        return _require_non_empty(value, str(getattr(info, "field_name", "field")))


class BenchmarkImportRequest(BaseModel):
    """API request payload for importing a benchmark directory."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        return _require_non_empty(value, "path")


class BenchmarkSummary(BaseModel):
    """Summary DTO for a registered benchmark."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    slug: str
    name: str
    description: str
    created_at: datetime


class BenchmarkVersionSummary(BaseModel):
    """Summary DTO for a benchmark version."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    benchmark_id: UUID
    benchmark_slug: str
    version: str
    status: BenchmarkVersionStatus
    content_hash: str | None
    frozen_at: datetime | None
    created_at: datetime


class BenchmarkVersionDetail(BenchmarkVersionSummary):
    """Detailed DTO for a benchmark version including counts."""

    inclusion_criteria: str
    case_count: int
    rubric_count: int


class TestCaseAssetDTO(BaseModel):
    """DTO for a persisted test case asset."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    ordinal: int
    modality: AssetModality
    uri: str
    sha256: str
    mime_type: str
    alt_description: str


class TestCaseDTO(BaseModel):
    """DTO for a persisted benchmark test case and its assets."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    case_key: str
    title: str
    category: str
    difficulty: CaseDifficulty
    prompt_text: str
    expected_behavior: str
    reference_answer: str | None
    safety_relevant: bool
    authored_by: str
    metadata: dict[str, JsonValue]
    assets: tuple[TestCaseAssetDTO, ...]


class RubricDimensionDTO(BaseModel):
    """DTO for a persisted rubric dimension."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    key: str
    name: str
    description: str
    scale_min: int
    scale_max: int
    pass_threshold: int
    scoring_guide: dict[str, str]
    applies_to: RubricAppliesTo


class PaginatedTestCases(BaseModel):
    """Cursor-paginated list of test cases."""

    model_config = ConfigDict(frozen=True)

    items: tuple[TestCaseDTO, ...]
    next_cursor: str | None


class PreparedAsset(BaseModel):
    """Validated and content-addressed asset ready for persistence."""

    model_config = ConfigDict(frozen=True)

    ordinal: int
    modality: AssetModality
    uri: str
    sha256: str
    mime_type: str
    alt_description: str


class PreparedCase(BaseModel):
    """Validated test case with resolved assets ready for persistence."""

    model_config = ConfigDict(frozen=True)

    case_key: str
    title: str
    category: str
    difficulty: CaseDifficulty
    prompt_text: str
    expected_behavior: str
    reference_answer: str | None
    safety_relevant: bool
    authored_by: str
    metadata: dict[str, JsonValue]
    assets: tuple[PreparedAsset, ...]


class BenchmarkImportPayload(BaseModel):
    """Complete validated import unit passed from service to repository."""

    model_config = ConfigDict(frozen=True)

    benchmark: BenchmarkYaml
    cases: tuple[PreparedCase, ...]
    content_hash: str
