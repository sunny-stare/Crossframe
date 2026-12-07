"""Business logic orchestrating model registrations, runs, cancel, and resume."""

from __future__ import annotations

import asyncio
import importlib.metadata
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import anyio

from evalbench.adapters.base import GenerationParams, ModelAdapter
from evalbench.adapters.registry import SecretResolver, build_adapter
from evalbench.engine.executor import CaseExecutionResult, RunExecutor
from evalbench.engine.resume import select_resumable_cases
from evalbench.errors import ConflictError, ValidationDomainError
from evalbench.logging import get_logger
from evalbench.schemas.run import (
    ModelConfigCreate,
    ModelConfigDTO,
    PaginatedRunResults,
    PaginatedRuns,
    RunAcceptedResponse,
    RunCaseFilter,
    RunCreateRequest,
    RunDTO,
    RunResultStatus,
    RunStatus,
)

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from pydantic import JsonValue

    from evalbench.clock import Clock
    from evalbench.schemas.benchmark import TestCaseDTO
    from evalbench.storage.assets import AssetStore

_logger = get_logger(__name__)
_TRACKED_PACKAGES: tuple[str, ...] = (
    "multimodal-eval-workbench",
    "pydantic",
    "httpx",
    "tenacity",
    "sqlalchemy",
)


class RunRepositoryProtocol(Protocol):
    """Persistence port required by RunService."""

    async def register_model_config(self, payload: ModelConfigCreate) -> ModelConfigDTO:
        """Persist or fetch existing model config."""

    async def list_model_configs(self) -> tuple[ModelConfigDTO, ...]:
        """List registered model configs."""

    async def get_model_config(self, config_id: UUID) -> ModelConfigDTO:
        """Fetch a model config by ID."""

    async def ensure_frozen_benchmark_version(self, version_id: UUID) -> None:
        """Raise NotFoundError or ConflictError if version is not frozen."""

    async def load_run_cases(
        self, version_id: UUID, case_filter: RunCaseFilter | None
    ) -> tuple[TestCaseDTO, ...]:
        """Load filtered cases for execution."""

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
        """Create queued run idempotently."""

    async def get_run(self, run_id: UUID) -> RunDTO:
        """Fetch run details."""

    async def list_runs(self, *, limit: int, cursor: str | None) -> PaginatedRuns:
        """List paginated runs."""

    async def list_run_results(
        self,
        run_id: UUID,
        *,
        status: RunResultStatus | None,
        category: str | None,
        limit: int,
        cursor: str | None,
    ) -> PaginatedRunResults:
        """List paginated run results."""

    async def upsert_run_result(self, run_id: UUID, result: CaseExecutionResult) -> object:
        """Persist one completed case result immediately."""

    async def get_existing_result_statuses(self, run_id: UUID) -> dict[UUID, RunResultStatus]:
        """Load existing per-case statuses for resume."""

    async def update_run_state(
        self,
        run_id: UUID,
        *,
        status: RunStatus,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        error: str | None = None,
    ) -> RunDTO:
        """Update run status, timestamps, and total cost."""


def _read_git_sha_sync() -> str | None:
    git_dir = Path(".git")
    head_file = git_dir / "HEAD"
    if not head_file.is_file():
        return None
    try:
        head_val = head_file.read_text(encoding="utf-8").strip()
        if head_val.startswith("ref: "):
            ref_path = git_dir / head_val.removeprefix("ref: ").strip()
            if ref_path.is_file():
                return ref_path.read_text(encoding="utf-8").strip() or None
            return None
        return head_val or None
    except OSError:
        return None


def _read_package_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    for pkg in _TRACKED_PACKAGES:
        try:
            versions[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            continue
    return versions


class RunService:
    """Coordinates model registrations and reproducible benchmark runs."""

    def __init__(
        self,
        *,
        repo: RunRepositoryProtocol,
        asset_store: AssetStore,
        clock: Clock,
        secret_resolver: SecretResolver,
        adapter_override: ModelAdapter | None = None,
    ) -> None:
        self._repo = repo
        self._asset_store = asset_store
        self._clock = clock
        self._secret_resolver = secret_resolver
        self._adapter_override = adapter_override
        self._tasks: dict[UUID, asyncio.Task[RunDTO]] = {}
        self._cancel_events: dict[UUID, asyncio.Event] = {}

    async def register_model_config(self, payload: ModelConfigCreate) -> ModelConfigDTO:
        """Register a model endpoint configuration (without storing secrets)."""
        return await self._repo.register_model_config(payload)

    async def list_model_configs(self) -> tuple[ModelConfigDTO, ...]:
        """List all registered model configurations."""
        return await self._repo.list_model_configs()

    async def start_run(
        self,
        req: RunCreateRequest,
        *,
        idempotency_key: str | None = None,
        schedule_background: bool = True,
    ) -> RunAcceptedResponse:
        """Validate frozen benchmark + model config, create run snapshot, and enqueue execution."""
        await self._repo.ensure_frozen_benchmark_version(req.benchmark_version_id)
        model_cfg = await self._repo.get_model_config(req.model_config_id)
        cases = await self._repo.load_run_cases(req.benchmark_version_id, req.case_filter)
        if not cases:
            raise ValidationDomainError("Selected benchmark version/filter has zero test cases.")

        git_sha = await anyio.to_thread.run_sync(_read_git_sha_sync)
        pkg_versions = _read_package_versions()
        snapshot: dict[str, JsonValue] = {
            "benchmark_version_id": str(req.benchmark_version_id),
            "model_config": model_cfg.model_dump(mode="json"),
            "concurrency": req.concurrency,
            "timeout_s": req.timeout_s,
            "seed": req.seed,
            "case_filter": req.case_filter.model_dump(mode="json") if req.case_filter else None,
            "total_cases": len(cases),
        }

        run_dto, created_new = await self._repo.create_run(
            benchmark_version_id=req.benchmark_version_id,
            model_config_id=req.model_config_id,
            idempotency_key=idempotency_key,
            config_snapshot=snapshot,
            git_sha=git_sha,
            package_versions=pkg_versions,
            seed=req.seed,
            total_cases=len(cases),
        )
        if created_new and schedule_background:
            self._schedule_execution(run_dto.id)

        return RunAcceptedResponse(
            id=run_dto.id,
            status=run_dto.status,
            total_cases=run_dto.total_cases,
            links={"self": f"/api/v1/runs/{run_dto.id}"},
        )

    async def execute_run(self, run_id: UUID) -> RunDTO:
        """Execute pending/resumable cases for a run and persist each result immediately."""
        run_dto = await self._repo.get_run(run_id)
        model_cfg = await self._repo.get_model_config(run_dto.model_config_id)
        case_filter = self._extract_case_filter(run_dto.config_snapshot)
        all_cases = await self._repo.load_run_cases(run_dto.benchmark_version_id, case_filter)
        existing_statuses = await self._repo.get_existing_result_statuses(run_id)
        pending_cases = select_resumable_cases(all_cases, existing_statuses)

        started_at = run_dto.started_at or self._clock.now()
        await self._repo.update_run_state(run_id, status=RunStatus.RUNNING, started_at=started_at)

        cancel_event = self._cancel_events.setdefault(run_id, asyncio.Event())
        if not pending_cases:
            return await self._repo.update_run_state(
                run_id,
                status=RunStatus.COMPLETED,
                finished_at=self._clock.now(),
            )

        adapter = self._resolve_adapter(model_cfg)
        params = GenerationParams(
            temperature=model_cfg.params.temperature,
            max_tokens=model_cfg.params.max_tokens,
            seed=run_dto.seed if run_dto.seed is not None else model_cfg.params.seed,
            top_p=model_cfg.params.top_p,
        )
        executor = RunExecutor(
            adapter=adapter,
            params=params,
            concurrency=self._extract_int(run_dto.config_snapshot, "concurrency", 4),
            timeout_s=self._extract_float(run_dto.config_snapshot, "timeout_s", 30.0),
            price_input_per_mtok=model_cfg.price_input_per_mtok,
            price_output_per_mtok=model_cfg.price_output_per_mtok,
        )

        async def _persist(result: CaseExecutionResult) -> None:
            await self._repo.upsert_run_result(run_id, result)

        try:
            await executor.execute_cases(
                pending_cases, on_result=_persist, cancel_event=cancel_event
            )
        except Exception as exc:
            _logger.exception("run_execution_failed", run_id=str(run_id), exc_info=exc)
            return await self._repo.update_run_state(
                run_id,
                status=RunStatus.FAILED,
                finished_at=self._clock.now(),
                error=str(exc),
            )

        final_status = RunStatus.CANCELLED if cancel_event.is_set() else RunStatus.COMPLETED
        return await self._repo.update_run_state(
            run_id,
            status=final_status,
            finished_at=self._clock.now(),
        )

    async def cancel_run(self, run_id: UUID) -> RunDTO:
        """Signal an active run to stop scheduling further cases and mark cancelled."""
        run_dto = await self._repo.get_run(run_id)
        if run_dto.status in {RunStatus.COMPLETED, RunStatus.CANCELLED}:
            return run_dto
        cancel_event = self._cancel_events.setdefault(run_id, asyncio.Event())
        cancel_event.set()
        return await self._repo.update_run_state(
            run_id,
            status=RunStatus.CANCELLED,
            finished_at=self._clock.now(),
        )

    async def resume_run(
        self, run_id: UUID, *, schedule_background: bool = True
    ) -> RunAcceptedResponse:
        """Re-queue missing/failed/timed-out cases for an interrupted or failed run."""
        run_dto = await self._repo.get_run(run_id)
        if run_dto.status == RunStatus.RUNNING:
            raise ConflictError(f"Run {run_id} is currently running.")

        self._cancel_events[run_id] = asyncio.Event()
        updated = await self._repo.update_run_state(run_id, status=RunStatus.QUEUED, error=None)
        if schedule_background:
            self._schedule_execution(run_id)
        return RunAcceptedResponse(
            id=updated.id,
            status=updated.status,
            total_cases=updated.total_cases,
            links={"self": f"/api/v1/runs/{updated.id}"},
        )

    async def get_run(self, run_id: UUID) -> RunDTO:
        """Retrieve run metadata and progress."""
        return await self._repo.get_run(run_id)

    async def list_runs(self, *, limit: int = 50, cursor: str | None = None) -> PaginatedRuns:
        """List cursor-paginated runs."""
        return await self._repo.list_runs(limit=limit, cursor=cursor)

    async def list_run_results(
        self,
        run_id: UUID,
        *,
        status: RunResultStatus | None = None,
        category: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> PaginatedRunResults:
        """List filtered, cursor-paginated results for a run."""
        return await self._repo.list_run_results(
            run_id,
            status=status,
            category=category,
            limit=limit,
            cursor=cursor,
        )

    async def wait_for_run(self, run_id: UUID) -> RunDTO:
        """Await an active background run task (used by tests and shutdown)."""
        task = self._tasks.get(run_id)
        if task is not None:
            return await task
        return await self._repo.get_run(run_id)

    async def shutdown(self) -> None:
        """Cancel and await any running background tasks on app shutdown."""
        for event in self._cancel_events.values():
            event.set()
        pending = list(self._tasks.values())
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def _schedule_execution(self, run_id: UUID) -> None:
        self._cancel_events[run_id] = asyncio.Event()
        task = asyncio.create_task(self.execute_run(run_id))
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(run_id, None))

    def _resolve_adapter(self, model_cfg: ModelConfigDTO) -> ModelAdapter:
        if self._adapter_override is not None:
            return self._adapter_override
        return build_adapter(
            provider=model_cfg.provider,
            model_id=model_cfg.model_id,
            base_url=model_cfg.params.base_url,
            api_key_env=model_cfg.params.api_key_env,
            asset_store=self._asset_store,
            secret_resolver=self._secret_resolver,
        )

    def _extract_case_filter(self, snapshot: dict[str, JsonValue]) -> RunCaseFilter | None:
        raw = snapshot.get("case_filter")
        if raw is None or not isinstance(raw, dict):
            return None
        return RunCaseFilter.model_validate(raw)

    def _extract_int(self, snapshot: dict[str, JsonValue], key: str, default: int) -> int:
        val = snapshot.get(key)
        return val if isinstance(val, int) and not isinstance(val, bool) else default

    def _extract_float(self, snapshot: dict[str, JsonValue], key: str, default: float) -> float:
        val = snapshot.get(key)
        return float(val) if isinstance(val, int | float) and not isinstance(val, bool) else default
