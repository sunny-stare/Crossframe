"""Unit tests for RunService, ModelParams secret guard, and /model-configs + /runs APIs."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import JsonValue, SecretStr, ValidationError

from evalbench.adapters.fake import FakeAdapter
from evalbench.api.app import create_app
from evalbench.api.deps import get_run_service
from evalbench.api.errors import PROBLEM_MEDIA_TYPE
from evalbench.config import Settings
from evalbench.errors import ConflictError, NotFoundError
from evalbench.schemas.benchmark import CaseDifficulty, TestCaseDTO
from evalbench.schemas.run import (
    ModelConfigCreate,
    ModelConfigDTO,
    ModelParams,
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
from evalbench.services.run_service import RunService
from evalbench.storage.assets import LocalAssetStore

if TYPE_CHECKING:
    from pathlib import Path

    from evalbench.engine.executor import CaseExecutionResult


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class _InMemoryRunRepo:
    def __init__(self, cases: tuple[TestCaseDTO, ...], *, frozen: bool = True) -> None:
        self.now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
        self.frozen = frozen
        self.cases = cases
        self.configs: dict[UUID, ModelConfigDTO] = {}
        self.runs: dict[UUID, RunDTO] = {}
        self.results: dict[tuple[UUID, UUID], RunResultDTO] = {}

    async def register_model_config(self, payload: ModelConfigCreate) -> ModelConfigDTO:
        p_hash = compute_params_hash(payload.params)
        for existing in self.configs.values():
            if (existing.provider, existing.model_id, existing.params_hash) == (
                payload.provider,
                payload.model_id,
                p_hash,
            ):
                return existing
        dto = ModelConfigDTO(
            id=uuid4(),
            name=payload.name,
            provider=payload.provider,
            model_id=payload.model_id,
            params=payload.params,
            params_hash=p_hash,
            adapter_version=payload.adapter_version,
            price_input_per_mtok=payload.price_input_per_mtok,
            price_output_per_mtok=payload.price_output_per_mtok,
            created_at=self.now,
        )
        self.configs[dto.id] = dto
        return dto

    async def list_model_configs(self) -> tuple[ModelConfigDTO, ...]:
        return tuple(self.configs.values())

    async def get_model_config(self, config_id: UUID) -> ModelConfigDTO:
        if config_id not in self.configs:
            raise NotFoundError("ModelConfig missing")
        return self.configs[config_id]

    async def ensure_frozen_benchmark_version(self, _version_id: UUID) -> None:
        if not self.frozen:
            raise ConflictError("Version must be frozen")

    async def load_run_cases(
        self, _version_id: UUID, case_filter: RunCaseFilter | None
    ) -> tuple[TestCaseDTO, ...]:
        items = list(self.cases)
        if case_filter and case_filter.categories:
            items = [c for c in items if c.category in case_filter.categories]
        if case_filter and case_filter.limit is not None:
            items = items[: case_filter.limit]
        return tuple(items)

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
        if idempotency_key is not None:
            for existing in self.runs.values():
                if existing.idempotency_key == idempotency_key:
                    return existing, False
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
            created_at=self.now,
            completed_cases=0,
            total_cases=total_cases,
        )
        self.runs[run.id] = run
        return run, True

    async def get_run(self, run_id: UUID) -> RunDTO:
        if run_id not in self.runs:
            raise NotFoundError("Run missing")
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
        _ = (limit, cursor)
        case_cats = {c.id: c.category for c in self.cases}
        rows = [
            r
            for (rid, _cid), r in self.results.items()
            if rid == run_id
            and (status is None or r.status == status)
            and (category is None or case_cats.get(r.test_case_id) == category)
        ]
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
            created_at=self.now,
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


def _sample_cases() -> tuple[TestCaseDTO, ...]:
    return (
        TestCaseDTO(
            id=uuid4(),
            case_key="c1",
            title="C1",
            category="bar_chart_qa",
            difficulty=CaseDifficulty.EASY,
            prompt_text="Q1?",
            expected_behavior="A1",
            reference_answer="A1",
            safety_relevant=False,
            authored_by="seed",
            metadata={},
            assets=(),
        ),
        TestCaseDTO(
            id=uuid4(),
            case_key="c2",
            title="C2",
            category="line_trend_qa",
            difficulty=CaseDifficulty.MEDIUM,
            prompt_text="Q2?",
            expected_behavior="A2",
            reference_answer="A2",
            safety_relevant=False,
            authored_by="seed",
            metadata={},
            assets=(),
        ),
    )


def test_model_params_rejects_raw_secret_in_api_key_env() -> None:
    bad_prefix = "sk-" + "testvalue"
    with pytest.raises(ValidationError, match="environment variable name"):
        ModelParams(api_key_env=bad_prefix)

    with pytest.raises(ValidationError, match="environment variable name"):
        ModelParams(api_key_env="lowercase_var")

    ok = ModelParams(api_key_env="MODEL_A_API_KEY", base_url="https://api.example.test/v1")
    assert ok.api_key_env == "MODEL_A_API_KEY"


async def test_runs_api_idempotency_filters_cancel_and_resume(tmp_path: Path) -> None:
    cases = _sample_cases()
    repo = _InMemoryRunRepo(cases)
    service = RunService(
        repo=repo,
        asset_store=LocalAssetStore(tmp_path / "assets"),
        clock=_FixedClock(repo.now),
        secret_resolver=lambda _k: None,
        adapter_override=FakeAdapter(),
    )
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://app:app@localhost:5432/app"),
        _env_file=None,
    )
    app = create_app(settings=settings)
    app.dependency_overrides[get_run_service] = lambda: service

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        mc_resp = await client.post(
            "/api/v1/model-configs",
            json={"name": "fake-v1", "provider": "fake", "model_id": "fake-1"},
        )
        assert mc_resp.status_code == 201
        mc_id = mc_resp.json()["id"]

        listed_mc = await client.get("/api/v1/model-configs")
        assert listed_mc.status_code == 200
        assert len(listed_mc.json()) == 1

        bv_id = str(uuid4())
        req_body = {"benchmark_version_id": bv_id, "model_config_id": mc_id, "concurrency": 2}
        r1 = await client.post("/api/v1/runs", json=req_body, headers={"Idempotency-Key": "idem-1"})
        r2 = await client.post("/api/v1/runs", json=req_body, headers={"Idempotency-Key": "idem-1"})
        assert r1.status_code == 202
        assert r2.status_code == 202
        assert r1.json()["id"] == r2.json()["id"]

        run_id = UUID(r1.json()["id"])
        await service.wait_for_run(run_id)

        run_detail = await client.get(f"/api/v1/runs/{run_id}")
        assert run_detail.status_code == 200
        assert run_detail.json()["status"] == "completed"
        assert run_detail.json()["completed_cases"] == 2

        filtered = await client.get(
            f"/api/v1/runs/{run_id}/results?status=ok&category=bar_chart_qa"
        )
        assert filtered.status_code == 200
        assert len(filtered.json()["items"]) == 1

        all_runs = await client.get("/api/v1/runs")
        assert all_runs.status_code == 200
        assert len(all_runs.json()["items"]) == 1

        cancelled = await client.post(f"/api/v1/runs/{run_id}/cancel")
        assert cancelled.status_code == 200

        resumed = await client.post(f"/api/v1/runs/{run_id}/resume")
        assert resumed.status_code == 202
        await service.wait_for_run(run_id)


async def test_start_run_rejects_draft_benchmark(tmp_path: Path) -> None:
    repo = _InMemoryRunRepo(_sample_cases(), frozen=False)
    service = RunService(
        repo=repo,
        asset_store=LocalAssetStore(tmp_path / "assets"),
        clock=_FixedClock(repo.now),
        secret_resolver=lambda _k: None,
    )
    mc = await service.register_model_config(
        ModelConfigCreate(name="f", provider="fake", model_id="f1")
    )
    with pytest.raises(ConflictError, match="frozen"):
        await service.start_run(
            RunCreateRequest(benchmark_version_id=uuid4(), model_config_id=mc.id)
        )

    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://app:app@localhost:5432/app"),
        _env_file=None,
    )
    app = create_app(settings=settings)
    app.dependency_overrides[get_run_service] = lambda: service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        resp = await c.post(
            "/api/v1/runs",
            json={"benchmark_version_id": str(uuid4()), "model_config_id": str(mc.id)},
        )
        assert resp.status_code == 409
        assert resp.headers["content-type"] == PROBLEM_MEDIA_TYPE
