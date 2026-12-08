"""Unit tests for ComparisonService and /api/v1/comparisons endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import JsonValue, SecretStr

from evalbench.api.app import create_app
from evalbench.api.deps import get_comparison_service
from evalbench.config import Settings
from evalbench.errors import NotFoundError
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
    FindingKind,
    PaginatedComparisons,
    PaginatedFindings,
)
from evalbench.schemas.evaluation import EvaluatorType
from evalbench.schemas.run import RunDTO, RunStatus
from evalbench.services.comparison_service import ComparisonService

if TYPE_CHECKING:
    from collections.abc import Sequence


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


class _MemComparisonRepo:
    def __init__(self) -> None:
        self.contexts: dict[UUID, RunComparisonContext] = {}
        self.comparisons: dict[UUID, ComparisonDTO] = {}
        self.findings: dict[UUID, list[ComparisonFindingDTO]] = {}
        self.audit_entries: list[dict[str, JsonValue]] = []

    async def load_run_context(self, run_id: UUID) -> RunComparisonContext:
        if run_id not in self.contexts:
            raise NotFoundError(f"Run {run_id} not found.")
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
        comp_id = uuid4()
        comp = ComparisonDTO(
            id=comp_id,
            baseline_run_id=baseline_run_id,
            candidate_run_id=candidate_run_id,
            created_at=datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
            summary=summary,
        )
        self.comparisons[comp_id] = comp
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
        self.audit_entries.append(audit_payload)
        return comp

    async def get_comparison(self, comparison_id: UUID) -> ComparisonDTO:
        if comparison_id not in self.comparisons:
            raise NotFoundError(f"Comparison {comparison_id} not found.")
        return self.comparisons[comparison_id]

    async def list_comparisons(self, *, limit: int, cursor: str | None) -> PaginatedComparisons:
        _ = cursor
        items = tuple(list(self.comparisons.values())[:limit])
        return PaginatedComparisons(items=items, next_cursor=None)

    async def list_findings(
        self,
        comparison_id: UUID,
        *,
        kind: FindingKind | None = None,
        dimension_key: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> PaginatedFindings:
        _ = cursor
        if comparison_id not in self.comparisons:
            raise NotFoundError(f"Comparison {comparison_id} not found.")
        rows = self.findings[comparison_id]
        if kind is not None:
            rows = [r for r in rows if r.kind == kind]
        if dimension_key is not None:
            rows = [r for r in rows if r.dimension_key == dimension_key]
        return PaginatedFindings(items=tuple(rows[:limit]), next_cursor=None)


def _seed_repo() -> tuple[_MemComparisonRepo, UUID, UUID, UUID]:
    repo = _MemComparisonRepo()
    ver_a = uuid4()
    ver_other = uuid4()
    base_id = uuid4()
    cand_id = uuid4()
    other_id = uuid4()
    c1, c2 = uuid4(), uuid4()
    br1, br2, cr1, cr2 = uuid4(), uuid4(), uuid4(), uuid4()

    repo.contexts[base_id] = RunComparisonContext(
        run=_make_run(base_id, ver_a),
        evaluations=(
            RunEvaluationRecord(
                br1, c1, "case-01", "task_correctness", EvaluatorType.RULE, "r1", 4, True
            ),
            RunEvaluationRecord(
                br2, c2, "case-02", "task_correctness", EvaluatorType.RULE, "r1", 4, True
            ),
            RunEvaluationRecord(
                br1, c1, "case-01", "task_correctness", EvaluatorType.HUMAN, "h1", 4, True
            ),
        ),
        reviews=(RunReviewRecord(br1, c1, uuid4(), "none", "Correct chart read", 20, True, ()),),
    )
    repo.contexts[cand_id] = RunComparisonContext(
        run=_make_run(cand_id, ver_a),
        evaluations=(
            RunEvaluationRecord(
                cr1, c1, "case-01", "task_correctness", EvaluatorType.RULE, "r1", 1, False
            ),
            RunEvaluationRecord(
                cr2, c2, "case-02", "task_correctness", EvaluatorType.RULE, "r1", 4, True
            ),
            RunEvaluationRecord(
                cr1, c1, "case-01", "task_correctness", EvaluatorType.HUMAN, "h1", 3, True
            ),
        ),
        reviews=(
            RunReviewRecord(
                cr1,
                c1,
                uuid4(),
                "major",
                "OCR misread on axis label",
                35,
                True,
                ("ocr_misread",),
            ),
        ),
    )
    repo.contexts[other_id] = RunComparisonContext(
        run=_make_run(other_id, ver_other),
        evaluations=(),
        reviews=(),
    )
    return repo, base_id, cand_id, other_id


@pytest.mark.asyncio
async def test_comparisons_api_and_regression_gate() -> None:
    repo, base_id, cand_id, other_id = _seed_repo()
    service = ComparisonService(repo=repo)
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://u:p@localhost:5432/db"),
        _env_file=None,
    )
    app = create_app(settings=settings)
    app.dependency_overrides[get_comparison_service] = lambda: service

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        diff_ver = await client.post(
            "/api/v1/comparisons",
            json={"baseline_run_id": str(base_id), "candidate_run_id": str(other_id)},
        )
        assert diff_ver.status_code == 422

        same_run = await client.post(
            "/api/v1/comparisons",
            json={"baseline_run_id": str(base_id), "candidate_run_id": str(base_id)},
        )
        assert same_run.status_code == 422

        created = await client.post(
            "/api/v1/comparisons",
            json={"baseline_run_id": str(base_id), "candidate_run_id": str(cand_id)},
        )
        assert created.status_code == 201
        comp = created.json()
        assert comp["summary"]["paired_cases"] == 2
        assert comp["summary"]["dimensions"][0]["regressed_count"] == 1
        assert comp["summary"]["human_vs_auto_disagreement"][0]["disagreement_count"] == 1
        assert comp["summary"]["tag_clusters"][0]["tag_key"] == "ocr_misread"

        idem = await client.post(
            "/api/v1/comparisons",
            json={"baseline_run_id": str(base_id), "candidate_run_id": str(cand_id)},
        )
        assert idem.status_code == 201
        assert idem.json()["id"] == comp["id"]

        conflict = await client.post(
            "/api/v1/comparisons",
            json={
                "baseline_run_id": str(base_id),
                "candidate_run_id": str(cand_id),
                "evaluator_basis": "human",
            },
        )
        assert conflict.status_code == 409

        listed = await client.get("/api/v1/comparisons")
        assert listed.status_code == 200
        assert len(listed.json()["items"]) == 1

        fetched = await client.get(f"/api/v1/comparisons/{comp['id']}")
        assert fetched.status_code == 200

        findings = await client.get(f"/api/v1/comparisons/{comp['id']}/findings?kind=regressed")
        assert findings.status_code == 200
        assert len(findings.json()["items"]) == 1
        assert findings.json()["items"][0]["delta"] == -3

    gate = await service.check_regression(
        ComparisonCreateRequest(baseline_run_id=base_id, candidate_run_id=cand_id),
        max_regressions=0,
    )
    assert gate.passed is False
    assert gate.regressed_total == 1
    assert len(repo.audit_entries) == 1
