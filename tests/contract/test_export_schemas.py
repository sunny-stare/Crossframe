"""Contract tests validating JSON exports against committed JSON Schemas and CSV round-trip."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import jsonschema  # type: ignore[import-untyped]  # no stubs
import pytest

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

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


class _ContractExportRepo:
    def __init__(
        self,
        run_ctx: RunExportContext,
        comp_ctx: tuple[ComparisonDTO, tuple[ComparisonFindingDTO, ...]],
    ) -> None:
        self._run_ctx = run_ctx
        self._comp_ctx = comp_ctx

    async def load_run_export_context(self, run_id: UUID) -> RunExportContext:
        if run_id != self._run_ctx.run.id:
            raise NotFoundError("Missing run")
        return self._run_ctx

    async def load_comparison_export_context(
        self, comparison_id: UUID
    ) -> tuple[ComparisonDTO, tuple[ComparisonFindingDTO, ...]]:
        if comparison_id != self._comp_ctx[0].id:
            raise NotFoundError("Missing comparison")
        return self._comp_ctx


def _build_contract_fixture() -> tuple[_ContractExportRepo, UUID, UUID]:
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
    run_ctx = RunExportContext(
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
    return _ContractExportRepo(run_ctx, (comp, (finding,))), run_id, comp_id


@pytest.mark.asyncio
async def test_exports_validate_against_committed_json_schemas_and_csv_roundtrip() -> None:
    repo, run_id, comp_id = _build_contract_fixture()
    service = ExportService(repo=repo)

    run_schema = json.loads((_FIXTURES / "run_export.schema.json").read_text(encoding="utf-8"))
    comp_schema = json.loads(
        (_FIXTURES / "comparison_export.schema.json").read_text(encoding="utf-8")
    )

    run_payload = await service.build_run_export(run_id)
    run_doc = json.loads(run_payload.model_dump_json())
    jsonschema.validate(instance=run_doc, schema=run_schema)

    comp_payload = await service.build_comparison_export(comp_id)
    comp_doc = json.loads(comp_payload.model_dump_json())
    jsonschema.validate(instance=comp_doc, schema=comp_schema)

    run_csv_chunks = [chunk async for chunk in service.iter_run_export_csv(run_payload)]
    run_rows = list(csv.DictReader(io.StringIO("".join(run_csv_chunks))))
    expected_score_rows = sum(len(r.scores) for r in run_payload.results)
    assert len(run_rows) == expected_score_rows
    assert {row["case_key"] for row in run_rows} == {"case-01", "case-02"}

    comp_csv_chunks = [chunk async for chunk in service.iter_comparison_export_csv(comp_payload)]
    comp_rows = list(csv.DictReader(io.StringIO("".join(comp_csv_chunks))))
    assert len(comp_rows) == len(comp_payload.findings)
    assert comp_rows[0]["kind"] == "regressed"
