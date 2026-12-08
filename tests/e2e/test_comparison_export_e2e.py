"""End-to-end test covering score -> compare -> export -> regression gate."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from evalbench.repositories.comparison_repo import (
    ComparisonFindingCreate,
    RunComparisonContext,
    RunEvaluationRecord,
    RunReviewRecord,
)
from evalbench.schemas.comparison import (
    ComparisonCreateRequest,
    ComparisonDTO,
    ComparisonFindingDTO,
    ComparisonSummaryPayload,
    EvaluatorBasis,
    FindingKind,
    PaginatedComparisons,
    PaginatedFindings,
)
from evalbench.schemas.evaluation import EvaluatorType
from evalbench.schemas.run import RunDTO, RunStatus
from evalbench.services.comparison_service import ComparisonService
from evalbench.services.export_service import ExportService

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic import JsonValue

    from evalbench.repositories.export_repo import RunExportContext


def _make_run(run_id: UUID, version_id: UUID) -> RunDTO:
    now = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
    return RunDTO(
        id=run_id,
        benchmark_version_id=version_id,
        model_config_id=uuid4(),
        status=RunStatus.COMPLETED,
        idempotency_key=None,
        config_snapshot={"total_cases": 2},
        git_sha="abc1234",
        package_versions={"pydantic": "2.8.0"},
        seed=1234,
        started_at=now,
        finished_at=now,
        total_cost_usd=Decimal("0.01"),
        error=None,
        created_at=now,
        completed_cases=2,
        total_cases=2,
    )


class _E2EStore:
    def __init__(self) -> None:
        self.contexts: dict[UUID, RunComparisonContext] = {}
        self.comparisons: dict[UUID, ComparisonDTO] = {}
        self.findings: dict[UUID, list[ComparisonFindingDTO]] = {}
        self.export_runs: dict[UUID, RunExportContext] = {}

    async def load_run_context(self, run_id: UUID) -> RunComparisonContext:
        return self.contexts[run_id]

    async def get_by_runs(
        self, baseline_run_id: UUID, candidate_run_id: UUID
    ) -> ComparisonDTO | None:
        for comp in self.comparisons.values():
            if (
                comp.baseline_run_id == baseline_run_id
                and comp.candidate_run_id == candidate_run_id
            ):
                return comp
        return None

    async def create_comparison(
        self,
        *,
        baseline_run_id: UUID,
        candidate_run_id: UUID,
        summary: ComparisonSummaryPayload,
        findings: Sequence[ComparisonFindingCreate],
        audit_payload: dict[str, JsonValue],
    ) -> ComparisonDTO:
        _ = audit_payload
        comp_id = uuid4()
        dto = ComparisonDTO(
            id=comp_id,
            baseline_run_id=baseline_run_id,
            candidate_run_id=candidate_run_id,
            created_at=datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
            summary=summary,
        )
        self.comparisons[comp_id] = dto
        self.findings[comp_id] = [
            ComparisonFindingDTO(
                id=uuid4(),
                comparison_id=comp_id,
                test_case_id=item.test_case_id,
                case_key=item.case_key,
                dimension_key=item.dimension_key,
                baseline_score=item.baseline_score,
                candidate_score=item.candidate_score,
                delta=item.delta,
                kind=item.kind,
                evaluator_basis=item.evaluator_basis,
            )
            for item in findings
        ]
        return dto

    async def get_comparison(self, comparison_id: UUID) -> ComparisonDTO:
        return self.comparisons[comparison_id]

    async def list_comparisons(self, *, limit: int, cursor: str | None) -> PaginatedComparisons:
        _ = (limit, cursor)
        return PaginatedComparisons(items=tuple(self.comparisons.values()), next_cursor=None)

    async def list_findings(
        self,
        comparison_id: UUID,
        *,
        kind: FindingKind | None = None,
        dimension_key: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> PaginatedFindings:
        _ = (kind, dimension_key, limit, cursor)
        return PaginatedFindings(items=tuple(self.findings[comparison_id]), next_cursor=None)

    async def load_run_export_context(self, run_id: UUID) -> RunExportContext:
        return self.export_runs[run_id]

    async def load_comparison_export_context(
        self, comparison_id: UUID
    ) -> tuple[ComparisonDTO, tuple[ComparisonFindingDTO, ...]]:
        return self.comparisons[comparison_id], tuple(self.findings[comparison_id])


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_compare_export_and_regression_gate_e2e() -> None:
    store = _E2EStore()
    version_id = uuid4()
    base_id = uuid4()
    cand_id = uuid4()
    c1, c2 = uuid4(), uuid4()
    br1, br2, cr1, cr2 = uuid4(), uuid4(), uuid4(), uuid4()

    store.contexts[base_id] = RunComparisonContext(
        run=_make_run(base_id, version_id),
        evaluations=(
            RunEvaluationRecord(
                br1, c1, "demo-01", "groundedness", EvaluatorType.RULE, "r", 4, True
            ),
            RunEvaluationRecord(
                br2, c2, "demo-02", "groundedness", EvaluatorType.RULE, "r", 4, True
            ),
        ),
        reviews=(),
    )
    store.contexts[cand_id] = RunComparisonContext(
        run=_make_run(cand_id, version_id),
        evaluations=(
            RunEvaluationRecord(
                cr1, c1, "demo-01", "groundedness", EvaluatorType.RULE, "r", 2, False
            ),
            RunEvaluationRecord(
                cr2, c2, "demo-02", "groundedness", EvaluatorType.RULE, "r", 4, True
            ),
        ),
        reviews=(
            RunReviewRecord(
                cr1, c1, uuid4(), "major", "Hallucinated bar", 40, True, ("hallucinated_object",)
            ),
            RunReviewRecord(cr2, c2, uuid4(), "none", "Accurate reading", 15, True, ()),
        ),
    )

    comp_svc = ComparisonService(repo=store)
    gate = await comp_svc.check_regression(
        ComparisonCreateRequest(
            baseline_run_id=base_id,
            candidate_run_id=cand_id,
            evaluator_basis=EvaluatorBasis.RULE,
        ),
        max_regressions=0,
    )
    assert gate.passed is False
    assert gate.regressed_total == 1

    export_svc = ExportService(repo=store)
    comp_payload = await export_svc.build_comparison_export(gate.comparison_id)
    doc = json.loads(comp_payload.model_dump_json())
    assert len(doc["findings"]) == 2
    csv_text = "".join([c async for c in export_svc.iter_comparison_export_csv(comp_payload)])
    csv_rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(csv_rows) == 2
