"""Unit tests for benchmark registry HTTP API routes."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import httpx
from pydantic import SecretStr

from evalbench.api.app import create_app
from evalbench.api.deps import get_benchmark_service
from evalbench.api.errors import PROBLEM_MEDIA_TYPE
from evalbench.config import Settings
from evalbench.errors import ConflictError, NotFoundError
from evalbench.schemas.benchmark import (
    BenchmarkSummary,
    BenchmarkVersionDetail,
    BenchmarkVersionStatus,
    BenchmarkVersionSummary,
    CaseDifficulty,
    PaginatedTestCases,
    RubricAppliesTo,
    RubricDimensionDTO,
    TestCaseDTO,
)


class _FakeBenchmarkService:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
        self.benchmark_id = uuid4()
        self.version_id = uuid4()
        self.frozen = False

    def _detail(self) -> BenchmarkVersionDetail:
        return BenchmarkVersionDetail(
            id=self.version_id,
            benchmark_id=self.benchmark_id,
            benchmark_slug="demo",
            version="0.1.0",
            status=BenchmarkVersionStatus.FROZEN if self.frozen else BenchmarkVersionStatus.DRAFT,
            content_hash="abc123",
            frozen_at=self.now if self.frozen else None,
            created_at=self.now,
            inclusion_criteria="Synthetic charts",
            case_count=1,
            rubric_count=1,
        )

    async def import_benchmark(self, _path: str) -> BenchmarkVersionDetail:
        return self._detail()

    async def list_benchmarks(self) -> tuple[BenchmarkSummary, ...]:
        return (
            BenchmarkSummary(
                id=self.benchmark_id,
                slug="demo",
                name="Demo",
                description="Desc",
                created_at=self.now,
            ),
        )

    async def list_versions(self, slug: str) -> tuple[BenchmarkVersionSummary, ...]:
        if slug != "demo":
            raise NotFoundError("Missing benchmark")
        d = self._detail()
        return (
            BenchmarkVersionSummary(
                id=d.id,
                benchmark_id=d.benchmark_id,
                benchmark_slug=d.benchmark_slug,
                version=d.version,
                status=d.status,
                content_hash=d.content_hash,
                frozen_at=d.frozen_at,
                created_at=d.created_at,
            ),
        )

    async def get_version(self, version_id: object) -> BenchmarkVersionDetail:
        if version_id != self.version_id:
            raise NotFoundError("Missing version")
        return self._detail()

    async def list_cases(
        self, _version_id: object, *, limit: int, cursor: str | None
    ) -> PaginatedTestCases:
        _ = (limit, cursor)
        return PaginatedTestCases(
            items=(
                TestCaseDTO(
                    id=uuid4(),
                    case_key="demo-001",
                    title="Peak",
                    category="bar_chart_qa",
                    difficulty=CaseDifficulty.EASY,
                    prompt_text="Which?",
                    expected_behavior="Q4",
                    reference_answer="Q4",
                    safety_relevant=False,
                    authored_by="seed",
                    metadata={},
                    assets=(),
                ),
            ),
            next_cursor=None,
        )

    async def get_rubric(self, _version_id: object) -> tuple[RubricDimensionDTO, ...]:
        return (
            RubricDimensionDTO(
                id=uuid4(),
                key="task_correctness",
                name="Task Correctness",
                description="Accuracy",
                scale_min=0,
                scale_max=4,
                pass_threshold=3,
                scoring_guide={"0": "bad", "1": "p", "2": "m", "3": "g", "4": "best"},
                applies_to=RubricAppliesTo.ALL,
            ),
        )

    async def freeze_version(self, _version_id: object) -> BenchmarkVersionDetail:
        if self.frozen:
            raise ConflictError("Already frozen")
        self.frozen = True
        return self._detail()


def _client(*, api_key: str | None = None) -> tuple[httpx.AsyncClient, _FakeBenchmarkService]:
    settings = Settings(
        database_url=SecretStr("postgresql+asyncpg://app:app@localhost:5432/app"),
        evalbench_api_key=SecretStr(api_key) if api_key else None,
        _env_file=None,
    )
    app = create_app(settings=settings)
    fake_service = _FakeBenchmarkService()
    app.dependency_overrides[get_benchmark_service] = lambda: fake_service
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    return client, fake_service


async def test_benchmark_endpoints_lifecycle_and_409() -> None:
    client, fake = _client()
    async with client:
        imported = await client.post("/api/v1/benchmarks/import", json={"path": "demo/0.1.0"})
        assert imported.status_code == 201
        assert imported.json()["status"] == "draft"

        listed = await client.get("/api/v1/benchmarks")
        assert listed.status_code == 200
        assert len(listed.json()) == 1

        versions = await client.get("/api/v1/benchmarks/demo/versions")
        assert versions.status_code == 200
        assert versions.json()[0]["version"] == "0.1.0"

        detail = await client.get(f"/api/v1/benchmark-versions/{fake.version_id}")
        assert detail.status_code == 200
        assert detail.json()["case_count"] == 1

        cases = await client.get(f"/api/v1/benchmark-versions/{fake.version_id}/cases?limit=10")
        assert cases.status_code == 200
        assert cases.json()["items"][0]["case_key"] == "demo-001"

        rubric = await client.get(f"/api/v1/benchmark-versions/{fake.version_id}/rubric")
        assert rubric.status_code == 200
        assert rubric.json()[0]["key"] == "task_correctness"

        frozen = await client.post(f"/api/v1/benchmark-versions/{fake.version_id}/freeze")
        assert frozen.status_code == 200
        assert frozen.json()["status"] == "frozen"

        double_freeze = await client.post(f"/api/v1/benchmark-versions/{fake.version_id}/freeze")
        assert double_freeze.status_code == 409
        assert double_freeze.headers["content-type"] == PROBLEM_MEDIA_TYPE


async def test_write_endpoints_enforce_api_key_when_configured() -> None:
    client, _fake = _client(api_key="secret-token")
    async with client:
        unauth = await client.post("/api/v1/benchmarks/import", json={"path": "demo/0.1.0"})
        assert unauth.status_code == 401
        assert unauth.headers["content-type"] == PROBLEM_MEDIA_TYPE

        authed = await client.post(
            "/api/v1/benchmarks/import",
            json={"path": "demo/0.1.0"},
            headers={"X-API-Key": "secret-token"},
        )
        assert authed.status_code == 201
