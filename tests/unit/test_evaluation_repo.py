"""Unit tests for EvaluationRepository using an in-memory session fake."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from evalbench.db.models.benchmark import RubricDimension, TestCase
from evalbench.db.models.evaluation import Evaluation
from evalbench.db.models.run import Run, RunResult
from evalbench.errors import NotFoundError
from evalbench.repositories.evaluation_repo import EvaluationRepository
from evalbench.schemas.benchmark import CaseDifficulty, RubricAppliesTo
from evalbench.schemas.evaluation import EvaluationCreateDTO, EvaluatorType
from evalbench.schemas.run import RunResultStatus, RunStatus

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class _FakeResult:
    def __init__(self, items: list[object]) -> None:
        self._items = items

    def scalar_one_or_none(self) -> object | None:
        return self._items[0] if self._items else None

    def scalar_one(self) -> object:
        return self._items[0]

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[object]:
        return self._items


class _FakeSession:
    def __init__(self, results: list[_FakeResult]) -> None:
        self._results = list(results)

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield

    async def execute(self, _stmt: object) -> _FakeResult:
        return self._results.pop(0) if self._results else _FakeResult([])


class _FakeDb:
    def __init__(self, results: list[_FakeResult]) -> None:
        self._session = _FakeSession(results)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[_FakeSession]:
        yield self._session


async def test_evaluation_repo_load_upsert_and_list() -> None:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    bv_id, mc_id, run_id, case_id, rr_id = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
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
        response_text="Q4",
        raw_response=None,
        latency_ms=10,
        input_tokens=5,
        output_tokens=1,
        cost_usd=Decimal("0"),
        attempts=1,
        error_type=None,
        error_message=None,
        created_at=now,
    )
    case_row = TestCase(
        id=case_id,
        benchmark_version_id=bv_id,
        case_key="c1",
        title="Title",
        category="bar_chart_qa",
        difficulty=CaseDifficulty.EASY,
        prompt_text="P",
        expected_behavior="Q4",
        reference_answer="Q4",
        safety_relevant=False,
        authored_by="seed",
        case_metadata={},
    )
    case_row.assets = []
    dim_row = RubricDimension(
        id=uuid4(),
        benchmark_version_id=bv_id,
        key="task_correctness",
        name="Task",
        description="Acc",
        scale_min=0,
        scale_max=4,
        pass_threshold=3,
        scoring_guide={"0": "0", "1": "1", "2": "2", "3": "3", "4": "4"},
        applies_to=RubricAppliesTo.ALL,
    )
    eval_row = Evaluation(
        id=uuid4(),
        run_result_id=rr_id,
        dimension_key="task_correctness",
        evaluator_type=EvaluatorType.RULE,
        evaluator_id="exact_match",
        score=4,
        passed=True,
        rationale="Match",
        created_at=now,
    )

    repo = EvaluationRepository(
        _FakeDb(  # type: ignore[arg-type]  # in-memory session fake
            [
                _FakeResult([run_row]),
                _FakeResult([rr_row]),
                _FakeResult([case_row]),
                _FakeResult([dim_row]),
                _FakeResult([eval_row]),  # upsert returning
                _FakeResult([1]),  # list_evaluations count
                _FakeResult([eval_row]),  # list_evaluations rows
            ]
        )
    )
    r_dto, cases, results, rubric = await repo.load_scoring_context(run_id)
    assert r_dto.id == run_id
    assert len(cases) == 1
    assert len(results) == 1
    assert rubric[0].key == "task_correctness"

    persisted = await repo.upsert_evaluations(
        [
            EvaluationCreateDTO(
                run_result_id=rr_id,
                dimension_key="task_correctness",
                evaluator_type=EvaluatorType.RULE,
                evaluator_id="exact_match",
                score=4,
                passed=True,
                rationale="Match",
            )
        ]
    )
    assert persisted[0].score == 4
    assert (await repo.list_evaluations_for_run(run_id))[0].evaluator_id == "exact_match"

    missing_repo = EvaluationRepository(_FakeDb([_FakeResult([])]))  # type: ignore[arg-type]  # in-memory session fake
    with pytest.raises(NotFoundError):
        await missing_repo.load_scoring_context(uuid4())
