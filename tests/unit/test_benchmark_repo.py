"""Unit tests for BenchmarkRepository persistence paths using an in-memory session fake."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError

from evalbench.db.models.benchmark import (
    Benchmark,
    BenchmarkVersion,
    RubricDimension,
    TestCase,
    TestCaseAsset,
)
from evalbench.errors import ConflictError, NotFoundError
from evalbench.repositories.benchmark_repo import BenchmarkRepository
from evalbench.schemas.benchmark import (
    AssetModality,
    BenchmarkImportPayload,
    BenchmarkVersionStatus,
    BenchmarkYaml,
    CaseDifficulty,
    PreparedAsset,
    PreparedCase,
    RubricAppliesTo,
    RubricDimensionYaml,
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


class _FakeAsyncSession:
    def __init__(self, results: list[_FakeResult]) -> None:
        self._results = list(results)
        self.added: list[object] = []
        self.executed: list[object] = []

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield

    def add(self, obj: object) -> None:
        if isinstance(
            obj, Benchmark | BenchmarkVersion | TestCase | TestCaseAsset | RubricDimension
        ):
            obj.id = uuid4()
        if isinstance(obj, Benchmark | BenchmarkVersion):
            obj.created_at = datetime(2026, 12, 7, tzinfo=UTC)
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def execute(self, stmt: object) -> _FakeResult:
        self.executed.append(stmt)
        if self._results:
            return self._results.pop(0)
        return _FakeResult([])


class _FakeDbManager:
    def __init__(self, results: list[_FakeResult], *, fail_on_execute: bool = False) -> None:
        self.fake_session = _FakeAsyncSession(results)
        self._fail = fail_on_execute

    @asynccontextmanager
    async def session(self) -> AsyncIterator[_FakeAsyncSession]:
        if self._fail:
            raise OperationalError("UPDATE", {}, OSError("frozen"))
        yield self.fake_session


def _sample_payload() -> BenchmarkImportPayload:
    dim = RubricDimensionYaml(
        key="task_correctness",
        name="Task",
        description="Accuracy",
        pass_threshold=3,
        scoring_guide={"0": "0", "1": "1", "2": "2", "3": "3", "4": "4"},
        applies_to=RubricAppliesTo.ALL,
    )
    bench = BenchmarkYaml(
        slug="demo",
        version="0.1.0",
        name="Demo",
        description="Desc",
        license="MIT",
        inclusion_criteria="Criteria",
        rubric=(dim,),
    )
    case = PreparedCase(
        case_key="c1",
        title="Case 1",
        category="bar_chart_qa",
        difficulty=CaseDifficulty.EASY,
        prompt_text="Prompt",
        expected_behavior="Expected",
        reference_answer="Ref",
        safety_relevant=False,
        authored_by="seed",
        metadata={},
        assets=(
            PreparedAsset(
                ordinal=0,
                modality=AssetModality.IMAGE,
                uri="ab/ab12.png",
                sha256="ab12",
                mime_type="image/png",
                alt_description="Alt",
            ),
        ),
    )
    return BenchmarkImportPayload(benchmark=bench, cases=(case,), content_hash="hash1")


async def test_repo_upsert_import_insert_and_idempotent_paths() -> None:
    payload = _sample_payload()
    db_new = _FakeDbManager(
        [
            _FakeResult([]),  # Benchmark lookup -> none
            _FakeResult([]),  # Version lookup -> none
            _FakeResult([1]),  # case_count
            _FakeResult([1]),  # rubric_count
        ]
    )
    repo_new = BenchmarkRepository(db_new)  # type: ignore[arg-type]  # in-memory session fake
    detail = await repo_new.upsert_import(payload)
    assert detail.benchmark_slug == "demo"
    assert detail.case_count == 1

    bench_row = Benchmark(
        id=uuid4(),
        slug="demo",
        name="Demo",
        description="Desc",
        created_at=datetime(2026, 12, 7, tzinfo=UTC),
    )
    version_row = BenchmarkVersion(
        id=uuid4(),
        benchmark_id=bench_row.id,
        version="0.1.0",
        status=BenchmarkVersionStatus.FROZEN,
        inclusion_criteria="Criteria",
        content_hash="different_hash",
        frozen_at=datetime(2026, 12, 7, tzinfo=UTC),
        created_at=datetime(2026, 12, 7, tzinfo=UTC),
    )
    db_frozen = _FakeDbManager([_FakeResult([bench_row]), _FakeResult([version_row])])
    repo_frozen = BenchmarkRepository(db_frozen)  # type: ignore[arg-type]  # in-memory session fake
    with pytest.raises(ConflictError, match="Frozen version"):
        await repo_frozen.upsert_import(payload)


async def test_repo_reads_freeze_and_update_guards() -> None:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    bench_row = Benchmark(id=uuid4(), slug="demo", name="Demo", description="Desc", created_at=now)
    draft_ver = BenchmarkVersion(
        id=uuid4(),
        benchmark_id=bench_row.id,
        version="0.1.0",
        status=BenchmarkVersionStatus.DRAFT,
        inclusion_criteria="Criteria",
        content_hash="hash1",
        frozen_at=None,
        created_at=now,
    )
    draft_ver.benchmark = bench_row

    db_freeze = _FakeDbManager(
        [
            _FakeResult([draft_ver]),
            _FakeResult([1]),
            _FakeResult([1]),
            _FakeResult([1]),
            _FakeResult([1]),
        ]
    )
    repo_freeze = BenchmarkRepository(db_freeze)  # type: ignore[arg-type]  # in-memory session fake
    frozen = await repo_freeze.freeze_version(draft_ver.id, frozen_at=now)
    assert frozen.status == BenchmarkVersionStatus.FROZEN

    case_row = TestCase(
        id=uuid4(),
        benchmark_version_id=draft_ver.id,
        case_key="c1",
        title="Title",
        category="cat",
        difficulty=CaseDifficulty.EASY,
        prompt_text="P",
        expected_behavior="E",
        reference_answer="R",
        safety_relevant=False,
        authored_by="a",
        case_metadata={},
    )
    case_row.assets = [
        TestCaseAsset(
            id=uuid4(),
            test_case_id=case_row.id,
            ordinal=0,
            modality=AssetModality.IMAGE,
            uri="ab/1.png",
            sha256="1",
            mime_type="image/png",
            alt_description="Alt",
        )
    ]
    dim_row = RubricDimension(
        id=uuid4(),
        benchmark_version_id=draft_ver.id,
        key="task_correctness",
        name="Task",
        description="Desc",
        scale_min=0,
        scale_max=4,
        pass_threshold=3,
        scoring_guide={"0": "0", "1": "1", "2": "2", "3": "3", "4": "4"},
        applies_to=RubricAppliesTo.ALL,
    )

    repo_reads = BenchmarkRepository(
        _FakeDbManager(  # type: ignore[arg-type]  # in-memory session fake
            [
                _FakeResult([bench_row]),  # list_benchmarks
                _FakeResult([bench_row]),  # list_versions bench
                _FakeResult([draft_ver]),  # list_versions rows
                _FakeResult([draft_ver.id]),  # list_cases exists
                _FakeResult([case_row, case_row]),  # list_cases limit+1
                _FakeResult([draft_ver.id]),  # get_rubric exists
                _FakeResult([dim_row]),  # get_rubric rows
            ]
        )
    )
    assert (await repo_reads.list_benchmarks())[0].slug == "demo"
    assert (await repo_reads.list_versions("demo"))[0].version == "0.1.0"
    page = await repo_reads.list_cases(draft_ver.id, limit=1, cursor=None)
    assert page.next_cursor == "c1"
    assert (await repo_reads.get_rubric(draft_ver.id))[0].key == "task_correctness"

    repo_missing = BenchmarkRepository(_FakeDbManager([_FakeResult([])]))  # type: ignore[arg-type]  # in-memory session fake
    with pytest.raises(NotFoundError):
        await repo_missing.get_version(uuid4())

    repo_trigger_err = BenchmarkRepository(
        _FakeDbManager([], fail_on_execute=True)  # type: ignore[arg-type]  # in-memory session fake
    )
    with pytest.raises(ConflictError, match="immutable"):
        await repo_trigger_err.update_case_prompt(uuid4(), "c1", "new")
