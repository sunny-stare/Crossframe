"""HTTP client used by the Streamlit workbench UI (talks only to FastAPI over HTTP)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import httpx

from evalbench.schemas.benchmark import BenchmarkSummary, BenchmarkVersionSummary
from evalbench.schemas.review import (
    AgreementReportResponse,
    ErrorTagDTO,
    ReviewDTO,
    ReviewerDTO,
    ReviewQueueItemDTO,
    ReviewSubmitRequest,
)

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
