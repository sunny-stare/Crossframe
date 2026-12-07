"""End-to-end tests with FakeAdapter: 10-case demo run, interrupt+resume, and no secrets."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest

from evalbench.adapters.fake import FakeAdapter
from evalbench.engine.redact import _TOKEN_PATTERN
from evalbench.engine.resume import select_resumable_cases
from evalbench.schemas.benchmark import (
    BenchmarkImportPayload,
    BenchmarkSummary,
    BenchmarkVersionDetail,
    BenchmarkVersionStatus,
    BenchmarkVersionSummary,
    PaginatedTestCases,
    RubricDimensionDTO,
    TestCaseAssetDTO,
    TestCaseDTO,
)
from evalbench.schemas.run import (
    ModelConfigCreate,
    ModelConfigDTO,
    PaginatedRunResults,
    PaginatedRuns,
    RunCaseFilter,
    RunCreateRequest,
    RunDTO,
    RunResultDTO,
    RunResultStatus,
    RunStatus,
    compute_params_hash,
)
from evalbench.services.benchmark_service import BenchmarkService
from evalbench.services.run_service import RunService
from evalbench.storage.assets import LocalAssetStore

if TYPE_CHECKING:
    from pydantic import JsonValue

    from evalbench.adapters.base import ModelRequest, ModelResponse
    from evalbench.engine.executor import CaseExecutionResult

_DEMO_ROOT = Path(__file__).resolve().parents[2] / "benchmarks"


class _Clock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class _MemBenchRepo:
    def __init__(self, now: datetime) -> None:
        self._now = now
        self.benchmarks: dict[str, BenchmarkSummary] = {}
        self.versions: dict[UUID, BenchmarkVersionDetail] = {}
        self.cases: dict[UUID, list[TestCaseDTO]] = {}
        self.rubrics: dict[UUID, list[RubricDimensionDTO]] = {}

    async def upsert_import(self, payload: BenchmarkImportPayload) -> BenchmarkVersionDetail:
        meta = payload.benchmark
        bench = self.benchmarks.setdefault(
            meta.slug,
            BenchmarkSummary(
                id=uuid4(),
                slug=meta.slug,
                name=meta.name,
                description=meta.description,
                created_at=self._now,
            ),
        )
        vid = uuid4()
        detail = BenchmarkVersionDetail(
            id=vid,
            benchmark_id=bench.id,
            benchmark_slug=bench.slug,
            version=meta.version,
            status=BenchmarkVersionStatus.DRAFT,
            content_hash=payload.content_hash,
            frozen_at=None,
            created_at=self._now,
            inclusion_criteria=meta.inclusion_criteria,
            case_count=len(payload.cases),
            rubric_count=len(meta.rubric),
        )
        self.versions[vid] = detail
        self.rubrics[vid] = []
        self.cases[vid] = [
            TestCaseDTO(
                id=uuid4(),
                case_key=case.case_key,
                title=case.title,
                category=case.category,
                difficulty=case.difficulty,
                prompt_text=case.prompt_text,
                expected_behavior=case.expected_behavior,
                reference_answer=case.reference_answer,
                safety_relevant=case.safety_relevant,
                authored_by=case.authored_by,
                metadata=case.metadata,
                assets=tuple(
                    TestCaseAssetDTO(
                        id=uuid4(),
                        ordinal=a.ordinal,
                        modality=a.modality,
                        uri=a.uri,
                        sha256=a.sha256,
                        mime_type=a.mime_type,
                        alt_description=a.alt_description,
                    )
                    for a in case.assets
                ),
            )
            for case in payload.cases
        ]
        return detail

    async def freeze_version(
        self, version_id: UUID, *, frozen_at: datetime
    ) -> BenchmarkVersionDetail:
        frozen = self.versions[version_id].model_copy(
            update={"status": BenchmarkVersionStatus.FROZEN, "frozen_at": frozen_at}
        )
        self.versions[version_id] = frozen
        return frozen

    async def list_benchmarks(self) -> tuple[BenchmarkSummary, ...]:
        return tuple(self.benchmarks.values())

    async def list_versions(self, slug: str) -> tuple[BenchmarkVersionSummary, ...]:
        return tuple(v for v in self.versions.values() if v.benchmark_slug == slug)

    async def get_version(self, version_id: UUID) -> BenchmarkVersionDetail:
        return self.versions[version_id]

    async def list_cases(
        self, version_id: UUID, *, limit: int, cursor: str | None
    ) -> PaginatedTestCases:
        items = [c for c in self.cases[version_id] if cursor is None or c.case_key > cursor]
        page = items[:limit]
        return PaginatedTestCases(items=tuple(page), next_cursor=None)

    async def get_rubric(self, version_id: UUID) -> tuple[RubricDimensionDTO, ...]:
        return tuple(self.rubrics[version_id])

    async def update_case_prompt(self, version_id: UUID, case_key: str, prompt_text: str) -> None:
        _ = (version_id, case_key, prompt_text)


class _MemRunRepo:
    def __init__(self, cases: tuple[TestCaseDTO, ...], now: datetime) -> None:
        self._now = now
        self._cases = cases
        self.configs: dict[UUID, ModelConfigDTO] = {}
        self.runs: dict[UUID, RunDTO] = {}
        self.results: dict[tuple[UUID, UUID], RunResultDTO] = {}

    async def register_model_config(self, payload: ModelConfigCreate) -> ModelConfigDTO:
        dto = ModelConfigDTO(
            id=uuid4(),
            name=payload.name,
            provider=payload.provider,
            model_id=payload.model_id,
            params=payload.params,
            params_hash=compute_params_hash(payload.params),
            adapter_version=payload.adapter_version,
            price_input_per_mtok=payload.price_input_per_mtok,
            price_output_per_mtok=payload.price_output_per_mtok,
            created_at=self._now,
        )
        self.configs[dto.id] = dto
        return dto

    async def list_model_configs(self) -> tuple[ModelConfigDTO, ...]:
        return tuple(self.configs.values())

    async def get_model_config(self, config_id: UUID) -> ModelConfigDTO:
        return self.configs[config_id]

    async def ensure_frozen_benchmark_version(self, _version_id: UUID) -> None:
        return None

    async def load_run_cases(
        self, _version_id: UUID, case_filter: RunCaseFilter | None
    ) -> tuple[TestCaseDTO, ...]:
        _ = case_filter
        return self._cases

    async def create_run(
        self,
        *,
        benchmark_version_id: UUID,
        model_config_id: UUID,
        idempotency_key: str | None,
        config_snapshot: dict[str, JsonValue],
        git_sha: str | None,
        package_versions: dict[str, str],
        seed: int | None,
        total_cases: int,
    ) -> tuple[RunDTO, bool]:
        run = RunDTO(
            id=uuid4(),
            benchmark_version_id=benchmark_version_id,
            model_config_id=model_config_id,
            status=RunStatus.QUEUED,
            idempotency_key=idempotency_key,
            config_snapshot=config_snapshot,
            git_sha=git_sha,
            package_versions=package_versions,
            seed=seed,
            started_at=None,
            finished_at=None,
            total_cost_usd=None,
            error=None,
            created_at=self._now,
            completed_cases=0,
            total_cases=total_cases,
        )
        self.runs[run.id] = run
        return run, True

    async def get_run(self, run_id: UUID) -> RunDTO:
        completed = sum(1 for (rid, _cid) in self.results if rid == run_id)
        return self.runs[run_id].model_copy(update={"completed_cases": completed})

    async def list_runs(self, *, limit: int, cursor: str | None) -> PaginatedRuns:
        _ = (limit, cursor)
        return PaginatedRuns(items=tuple(self.runs.values()), next_cursor=None)

    async def list_run_results(
        self,
        run_id: UUID,
        *,
        status: RunResultStatus | None,
        category: str | None,
        limit: int,
        cursor: str | None,
    ) -> PaginatedRunResults:
        _ = (status, category, limit, cursor)
        rows = [row for (rid, _cid), row in self.results.items() if rid == run_id]
        return PaginatedRunResults(items=tuple(rows), next_cursor=None)

    async def upsert_run_result(self, run_id: UUID, result: CaseExecutionResult) -> RunResultDTO:
        dto = RunResultDTO(
            id=uuid4(),
            run_id=run_id,
            test_case_id=result.test_case_id,
            status=result.status,
            request_payload=result.request_payload,
            response_text=result.response_text,
            raw_response=result.raw_response,
            latency_ms=result.latency_ms,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cost_usd=result.cost_usd,
            attempts=result.attempts,
            error_type=result.error_type,
            error_message=result.error_message,
            created_at=self._now,
        )
        self.results[(run_id, result.test_case_id)] = dto
        return dto

    async def get_existing_result_statuses(self, run_id: UUID) -> dict[UUID, RunResultStatus]:
        return {cid: row.status for (rid, cid), row in self.results.items() if rid == run_id}

    async def update_run_state(
        self,
        run_id: UUID,
        *,
        status: RunStatus,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        error: str | None = None,
    ) -> RunDTO:
        cur = self.runs[run_id]
        cost = sum(
            (r.cost_usd or Decimal("0")) for (rid, _cid), r in self.results.items() if rid == run_id
        )
        completed = sum(1 for (rid, _cid) in self.results if rid == run_id)
        updated = cur.model_copy(
            update={
                "status": status,
                "started_at": started_at or cur.started_at,
                "finished_at": finished_at,
                "error": error,
                "total_cost_usd": cost,
                "completed_cases": completed,
            }
        )
        self.runs[run_id] = updated
        return updated


class _InterruptingAdapter(FakeAdapter):
    def __init__(self, *, fail_after: int, svc: RunService, run_id_holder: list[UUID]) -> None:
        super().__init__()
        self._fail_after = fail_after
        self._svc = svc
        self._holder = run_id_holder

    def set_service(self, svc: RunService) -> None:
        self._svc = svc

    async def generate(self, request: ModelRequest, *, timeout_s: float) -> ModelResponse:
        resp = await super().generate(request, timeout_s=timeout_s)
        if len(self.calls) >= self._fail_after and self._holder:
            await self._svc.cancel_run(self._holder[0])
            await asyncio.sleep(0)
        return resp


@pytest.mark.e2e
async def test_e2e_10_case_run_and_kill_resume_no_secrets(tmp_path: Path) -> None:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    asset_store = LocalAssetStore(tmp_path / "assets")
    clock = _Clock(now)

    bench_svc = BenchmarkService(
        repo=_MemBenchRepo(now),
        asset_store=asset_store,
        clock=clock,
        benchmarks_root=_DEMO_ROOT,
    )
    imported = await bench_svc.import_benchmark("demo/0.1.0")
    frozen = await bench_svc.freeze_version(imported.id)
    assert frozen.status == BenchmarkVersionStatus.FROZEN
    cases = (await bench_svc.list_cases(frozen.id, limit=50)).items
    assert len(cases) == 10

    run_repo = _MemRunRepo(cases, now)
    run_svc = RunService(
        repo=run_repo,
        asset_store=asset_store,
        clock=clock,
        secret_resolver=lambda _k: None,
        adapter_override=FakeAdapter(),
    )
    mc = await run_svc.register_model_config(
        ModelConfigCreate(
            name="fake-e2e",
            provider="fake",
            model_id="fake-vlm-1",
            price_input_per_mtok=Decimal("0.50"),
            price_output_per_mtok=Decimal("1.50"),
        )
    )
    accepted = await run_svc.start_run(
        RunCreateRequest(benchmark_version_id=frozen.id, model_config_id=mc.id),
        schedule_background=False,
    )
    completed = await run_svc.execute_run(accepted.id)
    assert completed.status == RunStatus.COMPLETED
    assert completed.completed_cases == 10
    assert completed.total_cost_usd is not None
    assert completed.total_cost_usd > Decimal("0")
    assert completed.config_snapshot["total_cases"] == 10
    assert completed.git_sha is not None

    results = (await run_svc.list_run_results(completed.id, limit=50)).items
    assert len(results) == 10
    assert all(r.status == RunResultStatus.OK for r in results)

    dumped = json.dumps(
        [completed.model_dump(mode="json"), *[r.model_dump(mode="json") for r in results]]
    )
    assert not _TOKEN_PATTERN.search(dumped)

    # Kill-and-resume test: interrupt mid-run with concurrency=1 after 4 cases complete
    partial_repo = _MemRunRepo(cases, now)
    holder: list[UUID] = []
    partial_svc = RunService(
        repo=partial_repo,
        asset_store=asset_store,
        clock=clock,
        secret_resolver=lambda _k: None,
    )
    interrupt_adapter = _InterruptingAdapter(fail_after=4, svc=partial_svc, run_id_holder=holder)
    partial_svc = RunService(
        repo=partial_repo,
        asset_store=asset_store,
        clock=clock,
        secret_resolver=lambda _k: None,
        adapter_override=interrupt_adapter,
    )
    interrupt_adapter.set_service(partial_svc)
    mc2 = await partial_svc.register_model_config(
        ModelConfigCreate(name="fake-resume", provider="fake", model_id="fake-v1")
    )
    partial_acc = await partial_svc.start_run(
        RunCreateRequest(benchmark_version_id=frozen.id, model_config_id=mc2.id, concurrency=1),
        schedule_background=False,
    )
    holder.append(partial_acc.id)
    interrupted = await partial_svc.execute_run(partial_acc.id)
    assert interrupted.status == RunStatus.CANCELLED
    assert interrupted.completed_cases == 4

    existing = await partial_repo.get_existing_result_statuses(partial_acc.id)
    assert len(select_resumable_cases(cases, existing)) == 6

    healthy_adapter = FakeAdapter()
    resume_svc = RunService(
        repo=partial_repo,
        asset_store=asset_store,
        clock=clock,
        secret_resolver=lambda _k: None,
        adapter_override=healthy_adapter,
    )
    await resume_svc.resume_run(partial_acc.id, schedule_background=False)
    finished = await resume_svc.execute_run(partial_acc.id)
    assert finished.status == RunStatus.COMPLETED
    assert len(healthy_adapter.calls) == 6
    final_rows = (await resume_svc.list_run_results(finished.id, limit=50)).items
    assert len(final_rows) == 10
    assert len({r.test_case_id for r in final_rows}) == 10
    assert all(r.status == RunResultStatus.OK for r in final_rows)
