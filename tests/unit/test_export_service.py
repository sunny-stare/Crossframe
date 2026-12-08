"""Unit tests for ExportService and /api/v1/runs|comparisons/export endpoints."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr

from evalbench.api.app import create_app
from evalbench.api.deps import get_export_service
from evalbench.config import Settings
from evalbench.errors import NotFoundError
from evalbench.repositories.export_repo import ExportRunResultRecord, RunExportContext
from evalbench.schemas.comparison import (
    ComparisonDTO,
    ComparisonFindingDTO,
    ComparisonSummaryPayload,
    DimensionComparisonSummary,
    EvaluatorBasis,
    FindingKind,
)
from evalbench.schemas.export import ExportReviewItem, ExportScoreItem
from evalbench.schemas.run import (
    ModelConfigDTO,
    ModelParams,
    RunDTO,
    RunResultStatus,
    RunStatus,
    compute_params_hash,
)
from evalbench.services.export_service import ExportService


class _MemExportRepo:
    def __init__(self) -> None:
        self.run_contexts: dict[UUID, RunExportContext] = {}
        self.comp_contexts: dict[UUID, tuple[ComparisonDTO, tuple[ComparisonFindingDTO, ...]]] = {}

    async def load_run_export_context(self, run_id: UUID) -> RunExportContext:
        if run_id not in self.run_contexts:
            raise NotFoundError(f"Run {run_id} not found.")
        return self.run_contexts[run_id]

    async def load_comparison_export_context(
        self, comparison_id: UUID
    ) -> tuple[ComparisonDTO, tuple[ComparisonFindingDTO, ...]]:
        if comparison_id not in self.comp_contexts:
            raise NotFoundError(f"Comparison {comparison_id} not found.")
        return self.comp_contexts[comparison_id]


def _seed_export_repo() -> tuple[_MemExportRepo, UUID, UUID]:
    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    run_id = uuid4()
    comp_id = uuid4()
    params = ModelParams(temperature=0.0, max_tokens=256, seed=1234)
    model = ModelConfigDTO(
        id=uuid4(),
        name="fake-v1",
        provider="fake",
        model_id="fake-1",
        params=params,
        params_hash=compute_params_hash(params),
        adapter_version="1.0.0",
        price_input_per_mtok=Decimal("0"),
        price_output_per_mtok=Decimal("0"),
        created_at=now,
    )
    run = RunDTO(
        id=run_id,
        benchmark_version_id=uuid4(),
        model_config_id=model.id,
        status=RunStatus.COMPLETED,
        idempotency_key=None,
        config_snapshot={"total_cases": 2},
        git_sha="deadbeef",
        package_versions={"pydantic": "2.8.0"},
        seed=1234,
        started_at=now,
        finished_at=now,
        total_cost_usd=Decimal("0.0020"),
        error=None,
        created_at=now,
        completed_cases=2,
        total_cases=2,
    )
    records = (
        ExportRunResultRecord(
            run_result_id=uuid4(),
            case_key="case-01",
            status=RunResultStatus.OK,
            prompt_text="Read the total.",
            response_text="42",
            latency_ms=100,
            cost_usd=Decimal("0.0010"),
            scores=(
                ExportScoreItem(
                    dimension_key="task_correctness",
                    evaluator_type="rule",
                    evaluator_id="exact_match",
                    score=4,
                    passed=True,
                    rationale="Matched 42",
                ),
                ExportScoreItem(
                    dimension_key="task_correctness",
                    evaluator_type="human",
                    evaluator_id="rev-1",
                    score=4,
                    passed=True,
                    rationale="Verified",
                ),
            ),
            reviews=(
                ExportReviewItem(
                    reviewer_id=uuid4(),
                    severity="none",
                    rationale="Verified",
                    time_spent_seconds=12,
                    blind=True,
                    error_tags=(),
                ),
            ),
        ),
        ExportRunResultRecord(
            run_result_id=uuid4(),
            case_key="case-02",
            status=RunResultStatus.TIMEOUT,
            prompt_text="Read the delta.",
            response_text=None,
            latency_ms=None,
            cost_usd=Decimal("0.0010"),
            scores=(
                ExportScoreItem(
                    dimension_key="task_correctness",
                    evaluator_type="rule",
                    evaluator_id="exact_match",
                    score=0,
                    passed=False,
                    rationale="Empty output",
                ),
            ),
            reviews=(),
        ),
    )
    repo = _MemExportRepo()
    repo.run_contexts[run_id] = RunExportContext(
        run=run,
        model=model,
        benchmark_slug="demo",
        benchmark_version="0.1.0",
        content_hash="abc123",
        results=records,
    )
    comp = ComparisonDTO(
        id=comp_id,
        baseline_run_id=uuid4(),
        candidate_run_id=run_id,
        created_at=now,
        summary=ComparisonSummaryPayload(
            paired_cases=1,
            evaluator_basis=EvaluatorBasis.RULE,
            dimensions=(
                DimensionComparisonSummary(
                    dimension_key="task_correctness",
                    evaluator_basis=EvaluatorBasis.RULE,
                    paired_n=1,
                    baseline_mean=4.0,
                    candidate_mean=2.0,
                    mean_delta=-2.0,
                    baseline_pass_rate=1.0,
                    candidate_pass_rate=0.0,
                    regressed_count=1,
                    improved_count=0,
                    unchanged_count=0,
                    mcnemar_p_value=1.0,
                    wilcoxon_p_value=None,
                ),
            ),
        ),
    )
    finding = ComparisonFindingDTO(
        id=uuid4(),
        comparison_id=comp_id,
        test_case_id=uuid4(),
        case_key="case-01",
        dimension_key="task_correctness",
        baseline_score=4,
        candidate_score=2,
        delta=-2,
        kind=FindingKind.REGRESSED,
        evaluator_basis=EvaluatorBasis.RULE,
    )
    repo.comp_contexts[comp_id] = (comp, (finding,))
    return repo, run_id, comp_id


@pytest.mark.asyncio
async def test_export_endpoints_json_csv_and_404() -> None:
    repo, run_id, comp_id = _seed_export_repo()
    service = ExportService(repo=repo)
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://u:p@localhost:5432/db"),
        _env_file=None,
    )
    app = create_app(settings=settings)
    app.dependency_overrides[get_export_service] = lambda: service

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        run_json = await client.get(f"/api/v1/runs/{run_id}/export?format=json")
        assert run_json.status_code == 200
        body = run_json.json()
        assert body["summary"]["cases"] == 2
        assert body["summary"]["errors"] == 1
        assert body["summary"]["pass_rate_by_dimension"]["task_correctness"]["rule"] == 0.5
        assert body["summary"]["pass_rate_by_dimension"]["task_correctness"]["human"] == 1.0

        run_csv = await client.get(f"/api/v1/runs/{run_id}/export?format=csv")
        assert run_csv.status_code == 200
        rows = list(csv.DictReader(io.StringIO(run_csv.text)))
        assert len(rows) == 3
        assert rows[0]["case_key"] == "case-01"

        comp_json = await client.get(f"/api/v1/comparisons/{comp_id}/export?format=json")
        assert comp_json.status_code == 200
        assert comp_json.json()["findings"][0]["kind"] == "regressed"

        comp_csv = await client.get(f"/api/v1/comparisons/{comp_id}/export?format=csv")
        assert comp_csv.status_code == 200
        c_rows = list(csv.DictReader(io.StringIO(comp_csv.text)))
        assert len(c_rows) == 1
        assert c_rows[0]["delta"] == "-2"

        missing = await client.get(f"/api/v1/runs/{uuid4()}/export?format=json")
        assert missing.status_code == 404
        assert missing.headers["content-type"].startswith("application/problem+json")
