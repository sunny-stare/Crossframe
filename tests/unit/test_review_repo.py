"""Unit tests for ReviewRepository using an in-memory AsyncSession fake."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from evalbench.db.models.benchmark import RubricDimension, TestCase
from evalbench.db.models.review import ErrorTag, Review, Reviewer
from evalbench.db.models.run import ModelConfig, Run, RunResult
from evalbench.errors import ConflictError, NotFoundError, ValidationDomainError
from evalbench.repositories.review_repo import HumanScoreRecord, ReviewRepository
from evalbench.schemas.benchmark import CaseDifficulty, RubricAppliesTo
from evalbench.schemas.evaluation import EvaluatorType
from evalbench.schemas.review import (
    ReviewDimensionScoreInput,
    ReviewerCreate,
    ReviewerRole,
    ReviewSeverity,
    ReviewSubmitRequest,
)
from evalbench.schemas.run import RunResultStatus, RunStatus

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


class _FakeResult:
    def __init__(self, items: list[object]) -> None:
        self._items = items

    def scalar_one_or_none(self) -> object | None:
        return self._items[0] if self._items else None

    def scalars(self) -> _FakeResult:
        return self

    def all(self) -> list[object]:
        return self._items

    def __iter__(self) -> object:
        return iter(self._items)


class _FakeSession:
    def __init__(self, results: list[_FakeResult]) -> None:
        self._results = list(results)
        self.added: list[object] = []

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield

    def add(self, obj: object) -> None:
        now = datetime(2026, 12, 7, tzinfo=UTC)
        if isinstance(obj, Reviewer | ErrorTag | Review):
            obj.id = uuid4()
        if isinstance(obj, Reviewer):
            obj.created_at = now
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


async def test_review_repo_reviewer_tags_rubric_and_submit() -> None:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    repo_create = ReviewRepository(_FakeDb([_FakeResult([])]))  # type: ignore[arg-type]  # in-memory session fake
    rev = await repo_create.create_reviewer(
        ReviewerCreate(display_name="Alice", email="alice@example.com")
    )
    assert rev.role == ReviewerRole.REVIEWER

    tag = ErrorTag(
        id=uuid4(),
        taxonomy_version="1.0.0",
        key="ocr_misread",
        name="OCR",
        description="Bad digits",
    )
    repo_tags = ReviewRepository(_FakeDb([_FakeResult([tag])]))  # type: ignore[arg-type]  # in-memory session fake
    assert (await repo_tags.list_error_tags())[0].key == "ocr_misread"

    bv_id, rr_id, rev_id = uuid4(), uuid4(), uuid4()
    dim = RubricDimension(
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
    repo_rubric = ReviewRepository(
        _FakeDb([_FakeResult([bv_id]), _FakeResult([dim])])  # type: ignore[arg-type]  # in-memory session fake
    )
    assert (await repo_rubric.get_rubric_for_result(rr_id))[0].key == "task_correctness"

    rr = RunResult(
        id=rr_id,
        run_id=uuid4(),
        test_case_id=uuid4(),
        status=RunResultStatus.OK,
        request_payload={},
        response_text="ok",
        raw_response=None,
        latency_ms=10,
        input_tokens=1,
        output_tokens=1,
        cost_usd=None,
        attempts=1,
        error_type=None,
        error_message=None,
        created_at=now,
    )
    reviewer_row = Reviewer(
        id=rev_id,
        display_name="Alice",
        email="alice@example.com",
        role=ReviewerRole.REVIEWER,
        created_at=now,
    )
    repo_submit = ReviewRepository(
        _FakeDb(  # type: ignore[arg-type]  # in-memory session fake
            [
                _FakeResult([rr]),
                _FakeResult([reviewer_row]),
                _FakeResult([]),  # duplicate check -> none
                _FakeResult([tag]),  # error_tags lookup
            ]
        )
    )
    saved = await repo_submit.submit_review_atomic(
        ReviewSubmitRequest(
            run_result_id=rr_id,
            reviewer_id=rev_id,
            blind=True,
            scores=(ReviewDimensionScoreInput(dimension_key="task_correctness", score=2),),
            severity=ReviewSeverity.MINOR,
            error_tags=("ocr_misread",),
            rationale="Misread axis",
            time_spent_seconds=30,
        ),
        dimension_passed={"task_correctness": False},
        submitted_at=now,
    )
    assert saved.error_tags == ("ocr_misread",)

    repo_dup = ReviewRepository(
        _FakeDb([_FakeResult([rr]), _FakeResult([reviewer_row]), _FakeResult([uuid4()])])  # type: ignore[arg-type]  # in-memory session fake
    )
    with pytest.raises(ConflictError):
        await repo_dup.submit_review_atomic(
            ReviewSubmitRequest(
                run_result_id=rr_id,
                reviewer_id=rev_id,
                scores=(ReviewDimensionScoreInput(dimension_key="task_correctness", score=2),),
                severity=ReviewSeverity.MINOR,
                rationale="Dup",
                time_spent_seconds=10,
            ),
            dimension_passed={"task_correctness": False},
            submitted_at=now,
        )

    repo_bad_tag = ReviewRepository(
        _FakeDb(  # type: ignore[arg-type]  # in-memory session fake
            [_FakeResult([rr]), _FakeResult([reviewer_row]), _FakeResult([]), _FakeResult([])]
        )
    )
    with pytest.raises(ValidationDomainError, match="Unknown error tag"):
        await repo_bad_tag.submit_review_atomic(
            ReviewSubmitRequest(
                run_result_id=rr_id,
                reviewer_id=rev_id,
                scores=(ReviewDimensionScoreInput(dimension_key="task_correctness", score=2),),
                severity=ReviewSeverity.MINOR,
                error_tags=("nonexistent_tag",),
                rationale="Bad tag",
                time_spent_seconds=10,
            ),
            dimension_passed={"task_correctness": False},
            submitted_at=now,
        )


async def test_review_repo_queue_candidates_and_human_scores() -> None:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    bv_id, run_id, mc_id, tc_id, rr_id, rev_id = (uuid4() for _ in range(6))
    run_row = Run(
        id=run_id,
        benchmark_version_id=bv_id,
        model_config_id=mc_id,
        status=RunStatus.COMPLETED,
        idempotency_key=None,
        config_snapshot={},
        git_sha=None,
        package_versions={},
        seed=1234,
        started_at=now,
        finished_at=now,
        total_cost_usd=None,
        error=None,
        created_at=now,
    )
    mc_row = ModelConfig(
        id=mc_id,
        name="fake",
        provider="fake",
        model_id="f1",
        params={},
        params_hash="h",
        adapter_version="1",
        created_at=now,
    )
    tc_row = TestCase(
        id=tc_id,
        benchmark_version_id=bv_id,
        case_key="c1",
        title="T1",
        category="bar_chart_qa",
        difficulty=CaseDifficulty.EASY,
        prompt_text="P",
        expected_behavior="E",
        reference_answer="R",
        safety_relevant=False,
        authored_by="seed",
        case_metadata={},
    )
    tc_row.assets = []
    rr_row = RunResult(
        id=rr_id,
        run_id=run_id,
        test_case_id=tc_id,
        status=RunResultStatus.OK,
        request_payload={},
        response_text="ok",
        raw_response=None,
        latency_ms=10,
        input_tokens=1,
        output_tokens=1,
        cost_usd=None,
        attempts=1,
        error_type=None,
        error_message=None,
        created_at=now,
    )
    dim = RubricDimension(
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

    repo = ReviewRepository(
        _FakeDb(  # type: ignore[arg-type]  # in-memory session fake
            [
                _FakeResult([(rr_row, run_row, mc_row, tc_row)]),
                _FakeResult([dim]),
                _FakeResult([(rr_id, rev_id)]),
                _FakeResult(
                    [
                        (rr_id, "task_correctness", EvaluatorType.RULE, True),
                        (rr_id, "task_correctness", EvaluatorType.HUMAN, False),
                    ]
                ),
            ]
        )
    )
    candidates = await repo.load_queue_candidates(benchmark_version_id=bv_id)
    assert len(candidates) == 1
    assert candidates[0].has_rule_human_disagreement is True

    repo_missing = ReviewRepository(_FakeDb([_FakeResult([])]))  # type: ignore[arg-type]  # in-memory session fake
    with pytest.raises(NotFoundError):
        await repo_missing.ensure_reviewer_exists(uuid4())

    _unused = HumanScoreRecord("task_correctness", rr_id, str(rev_id), 4, True)
    assert _unused.passed is True
