"""Unit tests for ComparisonRepository and ExportRepository using in-memory session fakes."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from evalbench.db.models.benchmark import Benchmark, BenchmarkVersion, TestCase
from evalbench.db.models.comparison import AuditLog, Comparison, ComparisonFinding
from evalbench.db.models.evaluation import Evaluation
from evalbench.db.models.review import ErrorTag, Review, ReviewErrorTag
from evalbench.db.models.run import ModelConfig, Run, RunResult
from evalbench.errors import NotFoundError
from evalbench.repositories.comparison_repo import (
    ComparisonFindingCreate,
    ComparisonRepository,
)
from evalbench.repositories.export_repo import ExportRepository
from evalbench.schemas.benchmark import BenchmarkVersionStatus, CaseDifficulty
from evalbench.schemas.comparison import (
    ComparisonSummaryPayload,
    EvaluatorBasis,
    FindingKind,
)
from evalbench.schemas.evaluation import EvaluatorType
from evalbench.schemas.review import ReviewSeverity
from evalbench.schemas.run import RunResultStatus, RunStatus

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator


class _FakeResult:
    def __init__(self, items: list[object]) -> None:
        self._items = items

    def __iter__(self) -> Iterator[object]:
        return iter(self._items)

    def scalar_one_or_none(self) -> object | None:
        return self._items[0] if self._items else None

    def one_or_none(self) -> object | None:
        return self._items[0] if self._items else None

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[object]:
        return self._items


class _FakeSession:
    def __init__(self, results: list[_FakeResult]) -> None:
        self._results = list(results)
        self.added: list[object] = []

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield

    def add(self, obj: object) -> None:
        if isinstance(obj, Comparison):
            obj.id = obj.id or uuid4()
            obj.created_at = obj.created_at or datetime(2026, 12, 8, tzinfo=UTC)
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def execute(self, _stmt: object) -> _FakeResult:
        return self._results.pop(0) if self._results else _FakeResult([])


class _FakeDb:
    def __init__(self, results: list[_FakeResult]) -> None:
        self._session = _FakeSession(results)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[_FakeSession]:
        yield self._session


@pytest.mark.asyncio
async def test_comparison_repo_load_create_and_query() -> None:
    now = datetime(2026, 12, 8, tzinfo=UTC)
    bv_id, mc_id, run_id, case_id, rr_id = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    rev_id, reviewer_id, tag_id = uuid4(), uuid4(), uuid4()

    run_row = Run(
        id=run_id,
        benchmark_version_id=bv_id,
        model_config_id=mc_id,
        status=RunStatus.COMPLETED,
        idempotency_key=None,
        config_snapshot={"total_cases": 1},
        git_sha="abc",
        package_versions={},
        seed=1234,
        started_at=now,
        finished_at=now,
        total_cost_usd=Decimal("0"),
        error=None,
        created_at=now,
    )
    rr_row = RunResult(
        id=rr_id,
        run_id=run_id,
        test_case_id=case_id,
        status=RunResultStatus.OK,
        request_payload={},
        response_text="ok",
        raw_response=None,
        latency_ms=10,
        input_tokens=1,
        output_tokens=1,
        cost_usd=Decimal("0"),
        attempts=1,
        error_type=None,
        error_message=None,
        created_at=now,
    )
    ev_row = Evaluation(
        id=uuid4(),
        run_result_id=rr_id,
        dimension_key="task_correctness",
        evaluator_type=EvaluatorType.RULE,
        evaluator_id="exact_match",
        score=4,
        passed=True,
        rationale="ok",
        created_at=now,
    )
    link_row = ReviewErrorTag(review_id=rev_id, error_tag_id=tag_id)
    rev_row = Review(
        id=rev_id,
        run_result_id=rr_id,
        reviewer_id=reviewer_id,
        severity=ReviewSeverity.MINOR,
        rationale="Small flaw",
        time_spent_seconds=12,
        blind=True,
        submitted_at=now,
        tag_links=[link_row],
    )
    tag_row = ErrorTag(
        id=tag_id,
        taxonomy_version="1.0.0",
        key="ocr_misread",
        name="OCR misread",
        description="desc",
    )

    repo = ComparisonRepository(
        _FakeDb(  # type: ignore[arg-type]  # in-memory fake DatabaseManager
            [
                _FakeResult([run_row]),
                _FakeResult([(rr_row, "case-01")]),
                _FakeResult([ev_row]),
                _FakeResult([rev_row]),
                _FakeResult([tag_row]),
                _FakeResult([link_row]),
            ]
        )
    )
    ctx = await repo.load_run_context(run_id)
    assert ctx.run.id == run_id
    assert len(ctx.evaluations) == 1
    assert ctx.reviews[0].error_tags == ("ocr_misread",)

    db_create = _FakeDb([])
    repo_create = ComparisonRepository(
        db_create  # type: ignore[arg-type]  # in-memory fake DatabaseManager
    )
    summary = ComparisonSummaryPayload(
        paired_cases=1,
        evaluator_basis=EvaluatorBasis.RULE,
        dimensions=(),
    )
    created = await repo_create.create_comparison(
        baseline_run_id=run_id,
        candidate_run_id=uuid4(),
        summary=summary,
        findings=(
            ComparisonFindingCreate(
                test_case_id=case_id,
                case_key="case-01",
                dimension_key="task_correctness",
                baseline_score=4,
                candidate_score=3,
                delta=-1,
                kind=FindingKind.REGRESSED,
                evaluator_basis=EvaluatorBasis.RULE,
            ),
        ),
        audit_payload={"paired_cases": 1},
    )
    assert created.summary.paired_cases == 1
    assert any(isinstance(item, ComparisonFinding) for item in db_create._session.added)
    assert any(isinstance(item, AuditLog) for item in db_create._session.added)

    with pytest.raises(NotFoundError):
        await ComparisonRepository(
            _FakeDb([_FakeResult([])])  # type: ignore[arg-type]  # in-memory fake DatabaseManager
        ).get_comparison(uuid4())


@pytest.mark.asyncio
async def test_export_repo_load_contexts_and_not_found() -> None:
    now = datetime(2026, 12, 8, tzinfo=UTC)
    bv_id, b_id, mc_id, run_id, case_id, rr_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    run_row = Run(
        id=run_id,
        benchmark_version_id=bv_id,
        model_config_id=mc_id,
        status=RunStatus.COMPLETED,
        idempotency_key=None,
        config_snapshot={"total_cases": 1},
        git_sha="abc",
        package_versions={},
        seed=1234,
        started_at=now,
        finished_at=now,
        total_cost_usd=Decimal("0"),
        error=None,
        created_at=now,
    )
    mc_row = ModelConfig(
        id=mc_id,
        name="fake",
        provider="fake",
        model_id="fake-1",
        params={"temperature": 0.0, "max_tokens": 256, "seed": 1234},
        params_hash="h",
        adapter_version="1.0.0",
        price_input_per_mtok=Decimal("0"),
        price_output_per_mtok=Decimal("0"),
        created_at=now,
    )
    bv_row = BenchmarkVersion(
        id=bv_id,
        benchmark_id=b_id,
        version="0.1.0",
        status=BenchmarkVersionStatus.FROZEN,
        inclusion_criteria="criteria",
        content_hash="hash",
        frozen_at=now,
        created_at=now,
    )
    bench_row = Benchmark(
        id=b_id,
        slug="demo",
        name="Demo",
        description="desc",
        created_at=now,
    )
    tc_row = TestCase(
        id=case_id,
        benchmark_version_id=bv_id,
        case_key="case-01",
        title="Case 1",
        category="chart",
        difficulty=CaseDifficulty.EASY,
        prompt_text="What?",
        expected_behavior="Answer",
        reference_answer="42",
        safety_relevant=False,
        authored_by="author",
        case_metadata={},
    )
    rr_row = RunResult(
        id=rr_id,
        run_id=run_id,
        test_case_id=case_id,
        status=RunResultStatus.OK,
        request_payload={},
        response_text="42",
        raw_response=None,
        latency_ms=10,
        input_tokens=1,
        output_tokens=1,
        cost_usd=Decimal("0"),
        attempts=1,
        error_type=None,
        error_message=None,
        created_at=now,
    )

    repo = ExportRepository(
        _FakeDb(  # type: ignore[arg-type]  # in-memory fake DatabaseManager
            [
                _FakeResult([(run_row, mc_row, bv_row, bench_row)]),
                _FakeResult([(rr_row, tc_row)]),
                _FakeResult([]),
                _FakeResult([]),
            ]
        )
    )
    ctx = await repo.load_run_export_context(run_id)
    assert ctx.benchmark_slug == "demo"
    assert ctx.results[0].case_key == "case-01"

    with pytest.raises(NotFoundError):
        await ExportRepository(
            _FakeDb([_FakeResult([])])  # type: ignore[arg-type]  # in-memory fake DatabaseManager
        ).load_comparison_export_context(uuid4())
