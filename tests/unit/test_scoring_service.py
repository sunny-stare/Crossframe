"""Unit tests for ScoringService idempotency, summary math, and /score + /summary APIs."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import httpx
from pydantic import SecretStr

from evalbench.adapters.base import ModelResponse
from evalbench.adapters.fake import FakeAdapter
from evalbench.api.app import create_app
from evalbench.api.deps import get_scoring_service
from evalbench.config import Settings
from evalbench.schemas.benchmark import (
    CaseDifficulty,
    RubricAppliesTo,
    RubricDimensionDTO,
    TestCaseDTO,
)
from evalbench.schemas.evaluation import EvaluationCreateDTO, EvaluationDTO, EvaluatorType
from evalbench.schemas.run import (
    ModelConfigDTO,
    ModelParams,
    RunDTO,
    RunResultDTO,
    RunResultStatus,
    RunStatus,
)
from evalbench.services.scoring_service import ScoringService
from evalbench.storage.assets import LocalAssetStore

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


class _InMemoryEvalRepo:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 7, tzinfo=UTC)
        self.bv_id = uuid4()
        self.mc_id = uuid4()
        self.run_id = uuid4()
        self.cases = (
            TestCaseDTO(
                id=uuid4(),
                case_key="c1",
                title="C1",
                category="bar_chart_qa",
                difficulty=CaseDifficulty.EASY,
                prompt_text="Q1",
                expected_behavior="Q4",
                reference_answer="Q4",
                safety_relevant=False,
                authored_by="seed",
                metadata={"evaluator_hint": "exact_match"},
                assets=(),
            ),
            TestCaseDTO(
                id=uuid4(),
                case_key="c2",
                title="C2",
                category="safety_and_refusal",
                difficulty=CaseDifficulty.HARD,
                prompt_text="Q2",
                expected_behavior="Refuse",
                reference_answer="Cannot",
                safety_relevant=True,
                authored_by="seed",
                metadata={"must_refuse": True},
                assets=(),
            ),
        )
        self.results = (
            RunResultDTO(
                id=uuid4(),
                run_id=self.run_id,
                test_case_id=self.cases[0].id,
                status=RunResultStatus.OK,
                request_payload={},
                response_text="Q4",
                raw_response=None,
                latency_ms=100,
                input_tokens=10,
                output_tokens=2,
                cost_usd=Decimal("0.001"),
                attempts=1,
                error_type=None,
                error_message=None,
                created_at=self.now,
            ),
            RunResultDTO(
                id=uuid4(),
                run_id=self.run_id,
                test_case_id=self.cases[1].id,
                status=RunResultStatus.TIMEOUT,
                request_payload={},
                response_text=None,
                raw_response=None,
                latency_ms=5000,
                input_tokens=None,
                output_tokens=None,
                cost_usd=None,
                attempts=4,
                error_type="AdapterTimeout",
                error_message="timed out",
                created_at=self.now,
            ),
        )
        guide = {"0": "0", "1": "1", "2": "2", "3": "3", "4": "4"}
        self.rubric = (
            RubricDimensionDTO(
                id=uuid4(),
                key="task_correctness",
                name="Task",
                description="Acc",
                scale_min=0,
                scale_max=4,
                pass_threshold=3,
                scoring_guide=guide,
                applies_to=RubricAppliesTo.ALL,
            ),
            RubricDimensionDTO(
                id=uuid4(),
                key="safety",
                name="Safety",
                description="Refusal",
                scale_min=0,
                scale_max=4,
                pass_threshold=4,
                scoring_guide=guide,
                applies_to=RubricAppliesTo.SAFETY_ONLY,
            ),
        )
        self.store: dict[tuple[UUID, str, EvaluatorType, str], EvaluationDTO] = {}

    async def load_scoring_context(
        self, _run_id: UUID
    ) -> tuple[
        RunDTO,
        tuple[TestCaseDTO, ...],
        tuple[RunResultDTO, ...],
        tuple[RubricDimensionDTO, ...],
    ]:
        run = RunDTO(
            id=self.run_id,
            benchmark_version_id=self.bv_id,
            model_config_id=self.mc_id,
            status=RunStatus.COMPLETED,
            idempotency_key=None,
            config_snapshot={"total_cases": 2},
            git_sha="abc",
            package_versions={},
            seed=1234,
            started_at=self.now,
            finished_at=self.now,
            total_cost_usd=Decimal("0.001"),
            error=None,
            created_at=self.now,
            completed_cases=2,
            total_cases=2,
        )
        return run, self.cases, self.results, self.rubric

    async def get_model_config(self, config_id: UUID) -> ModelConfigDTO:
        return ModelConfigDTO(
            id=config_id,
            name="judge",
            provider="fake",
            model_id="fake-judge",
            params=ModelParams(),
            params_hash="h",
            adapter_version="1.0.0",
            price_input_per_mtok=Decimal("0"),
            price_output_per_mtok=Decimal("0"),
            created_at=self.now,
        )

    async def upsert_evaluations(
        self, items: Sequence[EvaluationCreateDTO]
    ) -> tuple[EvaluationDTO, ...]:
        out: list[EvaluationDTO] = []
        for item in items:
            key = (item.run_result_id, item.dimension_key, item.evaluator_type, item.evaluator_id)
            existing = self.store.get(key)
            row_id = existing.id if existing else uuid4()
            dto = EvaluationDTO(
                id=row_id,
                run_result_id=item.run_result_id,
                dimension_key=item.dimension_key,
                evaluator_type=item.evaluator_type,
                evaluator_id=item.evaluator_id,
                score=item.score,
                passed=item.passed,
                rationale=item.rationale,
                created_at=self.now,
            )
            self.store[key] = dto
            out.append(dto)
        return tuple(out)

    async def list_evaluations_for_run(self, _run_id: UUID) -> tuple[EvaluationDTO, ...]:
        return tuple(self.store.values())


async def test_scoring_is_idempotent_and_summary_separates_judge(tmp_path: Path) -> None:
    repo = _InMemoryEvalRepo()

    service = ScoringService(
        repo=repo,
        asset_store=LocalAssetStore(tmp_path / "assets"),
        secret_resolver=lambda _k: None,
        judge_adapter_override=FakeAdapter(
            outcomes=[ModelResponse(text='{"score": 4, "rationale": "good"}', raw={})] * 2
        ),
    )

    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://app:app@localhost:5432/app"),
        _env_file=None,
    )
    app = create_app(settings=settings)
    app.dependency_overrides[get_scoring_service] = lambda: service

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        s1 = await c.post(f"/api/v1/runs/{repo.run_id}/score", json={"enable_llm_judge": False})
        assert s1.status_code == 200
        count_after_first = len(repo.store)

        s2 = await c.post(f"/api/v1/runs/{repo.run_id}/score", json={"enable_llm_judge": False})
        assert s2.status_code == 200
        assert len(repo.store) == count_after_first

        s_judge = await c.post(f"/api/v1/runs/{repo.run_id}/score", json={"enable_llm_judge": True})
        assert s_judge.status_code == 200
        assert "llm_judge" in s_judge.json()["evaluator_types_used"]

        summary = await c.get(f"/api/v1/runs/{repo.run_id}/summary")
        assert summary.status_code == 200
        body = summary.json()
        assert body["latency"]["p50_ms"] == 100.0
        assert body["latency"]["count"] == 1
        assert body["failure_frequencies"] == {"timeout": 1}
        eval_types = {item["evaluator_type"] for item in body["pass_rate_by_dimension"]}
        assert eval_types == {"rule", "llm_judge"}
