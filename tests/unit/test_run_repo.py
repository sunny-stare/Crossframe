"""Unit tests for RunRepository using an in-memory AsyncSession fake."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from evalbench.db.models.benchmark import BenchmarkVersion, TestCase
from evalbench.db.models.run import ModelConfig, Run, RunResult
from evalbench.engine.executor import CaseExecutionResult
from evalbench.errors import ConflictError, NotFoundError
from evalbench.repositories.run_repo import RunRepository
from evalbench.schemas.benchmark import BenchmarkVersionStatus, CaseDifficulty
from evalbench.schemas.run import (
    ModelConfigCreate,
    ModelParams,
    RunCaseFilter,
    RunResultStatus,
    RunStatus,
    compute_params_hash,
)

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
        if isinstance(obj, ModelConfig | Run | RunResult):
            obj.id = uuid4()
            obj.created_at = now
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def execute(self, _stmt: object) -> _FakeResult:
        return self._results.pop(0) if self._results else _FakeResult([])


class _FakeDb:
    def __init__(self, results: list[_FakeResult]) -> None:
        self.fake_session = _FakeAsyncSession = _FakeSession(results)
        _ = _FakeAsyncSession

    @asynccontextmanager
    async def session(self) -> AsyncIterator[_FakeSession]:
        yield self.fake_session


async def test_run_repo_register_model_and_create_run() -> None:
    params = ModelParams()
    payload = ModelConfigCreate(
        name="fake-v1",
        provider="fake",
        model_id="fake-1",
        params=params,
        price_input_per_mtok=Decimal("0.1"),
        price_output_per_mtok=Decimal("0.2"),
    )
    repo = RunRepository(_FakeDb([_FakeResult([])]))  # type: ignore[arg-type]  # in-memory session fake
    created = await repo.register_model_config(payload)
    assert created.params_hash == compute_params_hash(params)

    now = datetime(2026, 12, 7, tzinfo=UTC)
    existing_mc = ModelConfig(
        id=uuid4(),
        name="fake-v1",
        provider="fake",
        model_id="fake-1",
        params=params.model_dump(mode="json"),
        params_hash=created.params_hash,
        adapter_version="1.0.0",
        price_input_per_mtok=Decimal("0.1"),
        price_output_per_mtok=Decimal("0.2"),
        created_at=now,
    )
    repo_list = RunRepository(_FakeDb([_FakeResult([existing_mc])]))  # type: ignore[arg-type]  # in-memory session fake
    assert (await repo_list.list_model_configs())[0].id == existing_mc.id

    repo_frozen = RunRepository(
        _FakeDb(  # type: ignore[arg-type]  # in-memory session fake
            [
                _FakeResult(
                    [
                        BenchmarkVersion(
                            id=uuid4(),
                            benchmark_id=uuid4(),
                            version="0.1.0",
                            status=BenchmarkVersionStatus.DRAFT,
                            inclusion_criteria="c",
                            content_hash="h",
                            frozen_at=None,
                            created_at=now,
                        )
                    ]
                )
            ]
        )
    )
    with pytest.raises(ConflictError, match="frozen"):
        await repo_frozen.ensure_frozen_benchmark_version(uuid4())


async def test_run_repo_cases_run_lifecycle_and_results() -> None:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    bv_id, mc_id = uuid4(), uuid4()
    case_row = TestCase(
        id=uuid4(),
        benchmark_version_id=bv_id,
        case_key="c1",
        title="Title",
        category="bar_chart_qa",
        difficulty=CaseDifficulty.EASY,
        prompt_text="P",
        expected_behavior="E",
        reference_answer="R",
        safety_relevant=False,
        authored_by="seed",
        case_metadata={},
    )
    case_row.assets = []
    repo_cases = RunRepository(_FakeDb([_FakeResult([case_row])]))  # type: ignore[arg-type]  # in-memory session fake
    loaded = await repo_cases.load_run_cases(
        bv_id, RunCaseFilter(categories=("bar_chart_qa",), limit=5)
    )
    assert len(loaded) == 1

    run_row = Run(
        id=uuid4(),
        benchmark_version_id=bv_id,
        model_config_id=mc_id,
        status=RunStatus.QUEUED,
        idempotency_key="k1",
        config_snapshot={"total_cases": 1},
        git_sha="abc",
        package_versions={"pydantic": "2.14"},
        seed=1234,
        started_at=None,
        finished_at=None,
        total_cost_usd=None,
        error=None,
        created_at=now,
    )
    res_row = RunResult(
        id=uuid4(),
        run_id=run_row.id,
        test_case_id=case_row.id,
        status=RunResultStatus.OK,
        request_payload={"messages": []},
        response_text="ok",
        raw_response={"p": "fake"},
        latency_ms=12,
        input_tokens=5,
        output_tokens=1,
        cost_usd=Decimal("0.0001"),
        attempts=1,
        error_type=None,
        error_message=None,
        created_at=now,
    )
    repo_run = RunRepository(
        _FakeDb(  # type: ignore[arg-type]  # in-memory session fake
            [
                _FakeResult([run_row]),  # create_run idempotency lookup
                _FakeResult([1]),  # count
                _FakeResult([res_row]),  # upsert_run_result returning
                _FakeResult([run_row]),  # update_run_state select
                _FakeResult([Decimal("0.0001")]),  # total_cost
                _FakeResult([1]),  # count
            ]
        )
    )
    existing_dto, created_new = await repo_run.create_run(
        benchmark_version_id=bv_id,
        model_config_id=mc_id,
        idempotency_key="k1",
        config_snapshot={"total_cases": 1},
        git_sha="abc",
        package_versions={"pydantic": "2.14"},
        seed=1234,
        total_cases=1,
    )
    assert created_new is False
    assert existing_dto.id == run_row.id

    upserted = await repo_run.upsert_run_result(
        run_row.id,
        CaseExecutionResult(
            test_case_id=case_row.id,
            status=RunResultStatus.OK,
            request_payload={"messages": []},
            response_text="ok",
            raw_response={"p": "fake"},
            latency_ms=12,
            input_tokens=5,
            output_tokens=1,
            cost_usd=Decimal("0.0001"),
            attempts=1,
            error_type=None,
            error_message=None,
        ),
    )
    assert upserted.status == RunResultStatus.OK

    updated = await repo_run.update_run_state(
        run_row.id, status=RunStatus.COMPLETED, finished_at=now
    )
    assert updated.total_cost_usd == Decimal("0.0001")

    repo_missing = RunRepository(_FakeDb([_FakeResult([])]))  # type: ignore[arg-type]  # in-memory session fake
    with pytest.raises(NotFoundError):
        await repo_missing.get_run(uuid4())

    repo_queries = RunRepository(
        _FakeDb(  # type: ignore[arg-type]
            [
                _FakeResult([run_row]),  # get_run
                _FakeResult([1]),  # _count_results
                _FakeResult([run_row, run_row]),  # list_runs (limit=1 -> has_more=True)
                _FakeResult([1]),  # _count_results
                _FakeResult([run_row.id]),  # list_run_results exists check
                _FakeResult([res_row, res_row]),  # list_run_results rows
                _FakeResult([]),  # list_run_results missing run
            ]
        )
    )
    fetched = await repo_queries.get_run(run_row.id)
    assert fetched.id == run_row.id
    assert fetched.completed_cases == 1

    page_runs = await repo_queries.list_runs(limit=1, cursor=str(uuid4()))
    assert len(page_runs.items) == 1
    assert page_runs.next_cursor == str(run_row.id)

    page_res = await repo_queries.list_run_results(
        run_row.id,
        status=RunResultStatus.OK,
        category="bar_chart_qa",
        limit=1,
        cursor=str(uuid4()),
    )
    assert len(page_res.items) == 1
    assert page_res.next_cursor == str(res_row.id)

    with pytest.raises(NotFoundError):
        await repo_queries.list_run_results(
            uuid4(), status=None, category=None, limit=10, cursor=None
        )
