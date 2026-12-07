"""Pydantic schemas for model configurations, evaluation runs, and run results."""

import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

_ENV_VAR_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Z0-9_]*$")
_RAW_SECRET_RE: Final[re.Pattern[str]] = re.compile(r"(?i)^(bearer\s+|sk-|hf_)")


class RunStatus(StrEnum):
    """Lifecycle status of an evaluation run."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RunResultStatus(StrEnum):
    """Execution outcome of an individual test case inside a run."""

    OK = "ok"
    ERROR = "error"
    TIMEOUT = "timeout"
    REFUSED_BY_PROVIDER = "refused_by_provider"


class ModelParams(BaseModel):
    """Non-secret inference parameters persisted with a ModelConfig."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    temperature: float = 0.0
    max_tokens: int = 512
    seed: int | None = 1234
    top_p: float | None = None
    base_url: str | None = None
    api_key_env: str | None = None

    @field_validator("api_key_env")
    @classmethod
    def _validate_api_key_env(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if _RAW_SECRET_RE.match(cleaned) or not _ENV_VAR_RE.match(cleaned):
            msg = "api_key_env must be an environment variable name (e.g. MODEL_A_API_KEY)"
            raise ValueError(msg)
        return cleaned

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


def compute_params_hash(params: ModelParams) -> str:
    """Compute canonical SHA-256 hash over ModelParams."""
    encoded = json.dumps(
        params.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ModelConfigCreate(BaseModel):
    """Request payload for registering a model adapter configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    provider: str
    model_id: str
    params: ModelParams = Field(default_factory=ModelParams)
    adapter_version: str = "1.0.0"
    price_input_per_mtok: Decimal = Decimal("0")
    price_output_per_mtok: Decimal = Decimal("0")

    @field_validator("name", "provider", "model_id", "adapter_version")
    @classmethod
    def _validate_non_empty(cls, value: str, info: object) -> str:
        cleaned = value.strip()
        if not cleaned:
            field_name = str(getattr(info, "field_name", "field"))
            msg = f"{field_name} must not be empty"
            raise ValueError(msg)
        return cleaned


class ModelConfigDTO(BaseModel):
    """Persisted model configuration DTO (never includes raw secrets)."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    name: str
    provider: str
    model_id: str
    params: ModelParams
    params_hash: str
    adapter_version: str
    price_input_per_mtok: Decimal
    price_output_per_mtok: Decimal
    created_at: datetime


class RunCaseFilter(BaseModel):
    """Optional filter narrowing which cases of a frozen version execute."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    categories: tuple[str, ...] | None = None
    limit: int | None = Field(default=None, ge=1)


class RunCreateRequest(BaseModel):
    """Request payload for `POST /api/v1/runs`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    benchmark_version_id: UUID
    model_config_id: UUID
    concurrency: int = Field(default=4, ge=1, le=32)
    case_filter: RunCaseFilter | None = None
    seed: int = 1234
    timeout_s: float = Field(default=30.0, gt=0.0, le=300.0)


class RunAcceptedResponse(BaseModel):
    """202 Accepted response returned when a run is queued."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    status: RunStatus
    total_cases: int
    links: dict[str, str]


class RunDTO(BaseModel):
    """Full run record with progress and reproducibility snapshot."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    benchmark_version_id: UUID
    model_config_id: UUID
    status: RunStatus
    idempotency_key: str | None
    config_snapshot: dict[str, JsonValue]
    git_sha: str | None
    package_versions: dict[str, str]
    seed: int | None
    started_at: datetime | None
    finished_at: datetime | None
    total_cost_usd: Decimal | None
    error: str | None
    created_at: datetime
    completed_cases: int = 0
    total_cases: int = 0


class RunResultDTO(BaseModel):
    """Single executed test case result within a run."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    run_id: UUID
    test_case_id: UUID
    status: RunResultStatus
    request_payload: dict[str, JsonValue]
    response_text: str | None
    raw_response: dict[str, JsonValue] | None
    latency_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: Decimal | None
    attempts: int
    error_type: str | None
    error_message: str | None
    created_at: datetime


class CaseExecutionResult(BaseModel):
    """Engine output produced by executing one TestCase against a ModelAdapter."""

    model_config = ConfigDict(frozen=True)

    test_case_id: UUID
    status: RunResultStatus
    request_payload: dict[str, JsonValue]
    response_text: str | None
    raw_response: dict[str, JsonValue] | None
    latency_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: Decimal | None
    attempts: int
    error_type: str | None
    error_message: str | None


class PaginatedRuns(BaseModel):
    """Cursor-paginated list of runs."""

    model_config = ConfigDict(frozen=True)

    items: tuple[RunDTO, ...]
    next_cursor: str | None


class PaginatedRunResults(BaseModel):
    """Cursor-paginated list of run results."""

    model_config = ConfigDict(frozen=True)

    items: tuple[RunResultDTO, ...]
    next_cursor: str | None


class RunCliModelSpec(BaseModel):
    """Model section inside a reproducible YAML run config."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    provider: str
    model_id: str
    temperature: float = 0.0
    max_tokens: int = 512
    seed: int | None = 1234
    top_p: float | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    price_input_per_mtok: Decimal = Decimal("0")
    price_output_per_mtok: Decimal = Decimal("0")


class RunCliConfig(BaseModel):
    """Top-level schema for `configs/<name>.yaml` consumed by `evalbench run`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    benchmark_path: str
    freeze_if_draft: bool = True
    model: RunCliModelSpec
    concurrency: int = Field(default=4, ge=1, le=32)
    timeout_s: float = Field(default=30.0, gt=0.0, le=300.0)
    seed: int = 1234
    categories: tuple[str, ...] | None = None
    limit: int | None = Field(default=None, ge=1)
