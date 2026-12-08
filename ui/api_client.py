"""HTTP client used by the Streamlit workbench UI (talks only to FastAPI over HTTP)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import httpx

from evalbench.schemas.benchmark import (
    BenchmarkSummary,
    BenchmarkVersionSummary,
    PaginatedTestCases,
)
from evalbench.schemas.comparison import (
    ComparisonCreateRequest,
    ComparisonDTO,
    FindingKind,
    PaginatedComparisons,
    PaginatedFindings,
)
from evalbench.schemas.evaluation import RunSummaryResponse
from evalbench.schemas.export import ExportFormat, RunExportPayload
from evalbench.schemas.review import (
    AgreementReportResponse,
    ErrorTagDTO,
    ReviewDTO,
    ReviewerDTO,
    ReviewQueueItemDTO,
    ReviewSubmitRequest,
)
from evalbench.schemas.run import ModelConfigDTO, PaginatedRuns

if TYPE_CHECKING:
    from uuid import UUID


class WorkbenchApiClient:
    """Thin synchronous HTTP client wrapping FastAPI v1 endpoints for Streamlit."""

    def __init__(self, base_url: str | None = None, api_key: str | None = None) -> None:
        raw_url = base_url or os.environ.get("EVALBENCH_API_URL", "http://localhost:8000")
        self._base_url = raw_url.rstrip("/")
        self._api_key = api_key or os.environ.get("EVALBENCH_API_KEY")

    def _headers(self) -> dict[str, str]:
        if self._api_key:
            return {"X-API-Key": self._api_key}
        return {}

    def list_reviewers(self) -> tuple[ReviewerDTO, ...]:
        """Fetch registered reviewers."""
        resp = httpx.get(f"{self._base_url}/api/v1/reviewers", timeout=10.0)
        resp.raise_for_status()
        return tuple(ReviewerDTO.model_validate(item) for item in resp.json())

    def create_reviewer(self, *, display_name: str, email: str) -> ReviewerDTO:
        """Create a human reviewer account."""
        resp = httpx.post(
            f"{self._base_url}/api/v1/reviewers",
            json={"display_name": display_name, "email": email, "role": "reviewer"},
            headers=self._headers(),
            timeout=10.0,
        )
        resp.raise_for_status()
        return ReviewerDTO.model_validate(resp.json())

    def list_error_tags(self) -> tuple[ErrorTagDTO, ...]:
        """Fetch active error taxonomy tags."""
        resp = httpx.get(f"{self._base_url}/api/v1/error-tags", timeout=10.0)
        resp.raise_for_status()
        return tuple(ErrorTagDTO.model_validate(item) for item in resp.json())

    def get_review_queue(
        self, *, reviewer_id: UUID, blind: bool = True, limit: int = 20
    ) -> tuple[ReviewQueueItemDTO, ...]:
        """Fetch prioritized review items for a reviewer."""
        resp = httpx.get(
            f"{self._base_url}/api/v1/review-queue",
            params={"reviewer_id": str(reviewer_id), "blind": blind, "limit": limit},
            timeout=10.0,
        )
        resp.raise_for_status()
        return tuple(ReviewQueueItemDTO.model_validate(item) for item in resp.json())

    def submit_review(self, payload: ReviewSubmitRequest) -> ReviewDTO:
        """Submit an atomic human review."""
        resp = httpx.post(
            f"{self._base_url}/api/v1/reviews",
            json=payload.model_dump(mode="json"),
            headers=self._headers(),
            timeout=10.0,
        )
        resp.raise_for_status()
        return ReviewDTO.model_validate(resp.json())

    def fetch_asset_bytes(self, uri: str) -> bytes:
        """Fetch benchmark asset image bytes from API storage endpoint."""
        resp = httpx.get(f"{self._base_url}/api/v1/assets/{uri}", timeout=10.0)
        resp.raise_for_status()
        return resp.content

    def list_benchmarks(self) -> tuple[BenchmarkSummary, ...]:
        """List benchmarks."""
        resp = httpx.get(f"{self._base_url}/api/v1/benchmarks", timeout=10.0)
        resp.raise_for_status()
        return tuple(BenchmarkSummary.model_validate(item) for item in resp.json())

    def list_versions(self, slug: str) -> tuple[BenchmarkVersionSummary, ...]:
        """List versions for a benchmark slug."""
        resp = httpx.get(f"{self._base_url}/api/v1/benchmarks/{slug}/versions", timeout=10.0)
        resp.raise_for_status()
        return tuple(BenchmarkVersionSummary.model_validate(item) for item in resp.json())

    def get_agreement(
        self, benchmark_version_id: UUID, *, dimension: str | None = None
    ) -> AgreementReportResponse:
        """Fetch Cohen's kappa and Krippendorff's alpha report."""
        params: dict[str, str] = {"benchmark_version_id": str(benchmark_version_id)}
        if dimension:
            params["dimension"] = dimension
        resp = httpx.get(f"{self._base_url}/api/v1/agreement", params=params, timeout=10.0)
        resp.raise_for_status()
        return AgreementReportResponse.model_validate(resp.json())

    def list_runs(self, *, limit: int = 50) -> PaginatedRuns:
        """List evaluation runs newest-first."""
        resp = httpx.get(f"{self._base_url}/api/v1/runs", params={"limit": limit}, timeout=10.0)
        resp.raise_for_status()
        return PaginatedRuns.model_validate(resp.json())

    def list_model_configs(self) -> tuple[ModelConfigDTO, ...]:
        """List registered model configurations."""
        resp = httpx.get(f"{self._base_url}/api/v1/model-configs", timeout=10.0)
        resp.raise_for_status()
        return tuple(ModelConfigDTO.model_validate(item) for item in resp.json())

    def get_run_summary(self, run_id: UUID) -> RunSummaryResponse:
        """Fetch aggregate run summary metrics."""
        resp = httpx.get(f"{self._base_url}/api/v1/runs/{run_id}/summary", timeout=10.0)
        resp.raise_for_status()
        return RunSummaryResponse.model_validate(resp.json())

    def export_run_json(self, run_id: UUID) -> RunExportPayload:
        """Fetch structured JSON export for a run."""
        resp = httpx.get(
            f"{self._base_url}/api/v1/runs/{run_id}/export",
            params={"format": ExportFormat.JSON.value},
            timeout=30.0,
        )
        resp.raise_for_status()
        return RunExportPayload.model_validate(resp.json())

    def export_run_raw(self, run_id: UUID, export_format: ExportFormat) -> bytes:
        """Download raw JSON or CSV bytes for a run export."""
        resp = httpx.get(
            f"{self._base_url}/api/v1/runs/{run_id}/export",
            params={"format": export_format.value},
            timeout=30.0,
        )
        resp.raise_for_status()
        return resp.content

    def list_benchmark_cases(self, version_id: UUID, *, limit: int = 200) -> PaginatedTestCases:
        """Fetch test cases and asset metadata for a benchmark version."""
        resp = httpx.get(
            f"{self._base_url}/api/v1/benchmark-versions/{version_id}/cases",
            params={"limit": limit},
            timeout=15.0,
        )
        resp.raise_for_status()
        return PaginatedTestCases.model_validate(resp.json())

    def create_comparison(self, payload: ComparisonCreateRequest) -> ComparisonDTO:
        """Create or retrieve a baseline-vs-candidate run comparison."""
        resp = httpx.post(
            f"{self._base_url}/api/v1/comparisons",
            json=payload.model_dump(mode="json"),
            headers=self._headers(),
            timeout=30.0,
        )
        resp.raise_for_status()
        return ComparisonDTO.model_validate(resp.json())

    def list_comparisons(self, *, limit: int = 50) -> PaginatedComparisons:
        """List persisted comparisons newest-first."""
        resp = httpx.get(
            f"{self._base_url}/api/v1/comparisons",
            params={"limit": limit},
            timeout=10.0,
        )
        resp.raise_for_status()
        return PaginatedComparisons.model_validate(resp.json())

    def get_comparison(self, comparison_id: UUID) -> ComparisonDTO:
        """Fetch a persisted comparison summary."""
        resp = httpx.get(f"{self._base_url}/api/v1/comparisons/{comparison_id}", timeout=10.0)
        resp.raise_for_status()
        return ComparisonDTO.model_validate(resp.json())

    def list_comparison_findings(
        self,
        comparison_id: UUID,
        *,
        kind: FindingKind | None = None,
        dimension_key: str | None = None,
        limit: int = 200,
    ) -> PaginatedFindings:
        """List paired findings for a comparison."""
        params: dict[str, str | int] = {"limit": limit}
        if kind is not None:
            params["kind"] = kind.value
        if dimension_key is not None:
            params["dimension_key"] = dimension_key
        resp = httpx.get(
            f"{self._base_url}/api/v1/comparisons/{comparison_id}/findings",
            params=params,
            timeout=15.0,
        )
        resp.raise_for_status()
        return PaginatedFindings.model_validate(resp.json())

    def export_comparison_raw(self, comparison_id: UUID, export_format: ExportFormat) -> bytes:
        """Download raw JSON or CSV bytes for a comparison export."""
        resp = httpx.get(
            f"{self._base_url}/api/v1/comparisons/{comparison_id}/export",
            params={"format": export_format.value},
            timeout=30.0,
        )
        resp.raise_for_status()
        return resp.content
