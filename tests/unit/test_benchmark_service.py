"""Unit tests for BenchmarkService import, validation, idempotency, freeze, and CLI."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from typer.testing import CliRunner

from evalbench.cli import _normalize_relative_path
from evalbench.cli import app as cli_app
from evalbench.errors import ConflictError, NotFoundError, ValidationDomainError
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
from evalbench.services.benchmark_service import BenchmarkService
from evalbench.storage.assets import LocalAssetStore

_DEMO_DIR = Path(__file__).resolve().parents[2] / "benchmarks" / "demo" / "0.1.0"


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class _InMemoryBenchmarkRepo:
    def __init__(self, now: datetime) -> None:
        self._now = now
        self.benchmarks: dict[str, BenchmarkSummary] = {}
        self.versions: dict[UUID, BenchmarkVersionDetail] = {}
        self.cases: dict[UUID, list[TestCaseDTO]] = {}
        self.rubrics: dict[UUID, list[RubricDimensionDTO]] = {}

    async def upsert_import(self, payload: BenchmarkImportPayload) -> BenchmarkVersionDetail:
        meta = payload.benchmark
        if meta.slug not in self.benchmarks:
            self.benchmarks[meta.slug] = BenchmarkSummary(
                id=uuid4(),
                slug=meta.slug,
                name=meta.name,
                description=meta.description,
                created_at=self._now,
            )
        bench = self.benchmarks[meta.slug]
        existing = next(
            (
                v
                for v in self.versions.values()
                if v.benchmark_id == bench.id and v.version == meta.version
            ),
            None,
        )
        if existing is not None:
            if existing.content_hash == payload.content_hash:
                return existing
            if existing.status == BenchmarkVersionStatus.FROZEN:
                raise ConflictError("Frozen benchmark version cannot be overwritten.")
            version_id = existing.id
        else:
            version_id = uuid4()

        detail = BenchmarkVersionDetail(
            id=version_id,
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
        self.versions[version_id] = detail
        self.rubrics[version_id] = [
            RubricDimensionDTO(
                id=uuid4(),
                key=dim.key,
                name=dim.name,
                description=dim.description,
                scale_min=dim.scale_min,
                scale_max=dim.scale_max,
                pass_threshold=dim.pass_threshold,
                scoring_guide=dim.scoring_guide,
                applies_to=dim.applies_to,
            )
            for dim in sorted(meta.rubric, key=lambda item: item.key)
        ]
        self.cases[version_id] = [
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
                        ordinal=asset.ordinal,
                        modality=asset.modality,
                        uri=asset.uri,
                        sha256=asset.sha256,
                        mime_type=asset.mime_type,
                        alt_description=asset.alt_description,
                    )
                    for asset in case.assets
                ),
            )
            for case in payload.cases
        ]
        return detail

    async def freeze_version(
        self, version_id: UUID, *, frozen_at: datetime
    ) -> BenchmarkVersionDetail:
        existing = self.versions.get(version_id)
        if existing is None:
            raise NotFoundError("Not found")
        if existing.status == BenchmarkVersionStatus.FROZEN:
            raise ConflictError("Already frozen")
        frozen = existing.model_copy(
            update={"status": BenchmarkVersionStatus.FROZEN, "frozen_at": frozen_at}
        )
        self.versions[version_id] = frozen
        return frozen

    async def list_benchmarks(self) -> tuple[BenchmarkSummary, ...]:
        return tuple(self.benchmarks.values())

    async def list_versions(self, slug: str) -> tuple[BenchmarkVersionSummary, ...]:
        return tuple(v for v in self.versions.values() if v.benchmark_slug == slug)

    async def get_version(self, version_id: UUID) -> BenchmarkVersionDetail:
        if version_id not in self.versions:
            raise NotFoundError("Not found")
        return self.versions[version_id]

    async def list_cases(
        self, version_id: UUID, *, limit: int, cursor: str | None
    ) -> PaginatedTestCases:
        items = [c for c in self.cases[version_id] if cursor is None or c.case_key > cursor]
        page = items[:limit]
        next_cursor = page[-1].case_key if len(items) > limit and page else None
        return PaginatedTestCases(items=tuple(page), next_cursor=next_cursor)

    async def get_rubric(self, version_id: UUID) -> tuple[RubricDimensionDTO, ...]:
        return tuple(self.rubrics[version_id])

    async def update_case_prompt(self, version_id: UUID, case_key: str, prompt_text: str) -> None:
        version = self.versions[version_id]
        if version.status == BenchmarkVersionStatus.FROZEN:
            raise ConflictError("Frozen version is immutable")
        updated = [
            c.model_copy(update={"prompt_text": prompt_text}) if c.case_key == case_key else c
            for c in self.cases[version_id]
        ]
        self.cases[version_id] = updated


def _build_service(tmp_path: Path, benchmarks_root: Path) -> BenchmarkService:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    return BenchmarkService(
        repo=_InMemoryBenchmarkRepo(now),
        asset_store=LocalAssetStore(tmp_path / "assets"),
        clock=_FixedClock(now),
        benchmarks_root=benchmarks_root,
    )


async def test_import_demo_benchmark_is_idempotent_and_freezable(tmp_path: Path) -> None:
    service = _build_service(tmp_path, _DEMO_DIR.parents[1])

    first = await service.import_benchmark("demo/0.1.0")
    second = await service.import_benchmark("demo/0.1.0")

    assert first.id == second.id
    assert first.content_hash == second.content_hash
    assert first.case_count == 10
    assert first.rubric_count == 6
    assert first.status == BenchmarkVersionStatus.DRAFT

    page1 = await service.list_cases(first.id, limit=4)
    assert len(page1.items) == 4
    assert page1.next_cursor == "demo-004"
    page2 = await service.list_cases(first.id, limit=10, cursor=page1.next_cursor)
    assert len(page2.items) == 6
    assert page2.next_cursor is None

    rubric = await service.get_rubric(first.id)
    assert len(rubric) == 6

    frozen = await service.freeze_version(first.id)
    assert frozen.status == BenchmarkVersionStatus.FROZEN
    assert frozen.frozen_at == datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

    with pytest.raises(ConflictError):
        await service.freeze_version(first.id)

    with pytest.raises(ConflictError):
        await service.update_case_prompt(first.id, "demo-001", "mutated")


def _copy_demo_benchmark(tmp_path: Path) -> Path:
    root = tmp_path / "benchmarks"
    target = root / "demo" / "0.1.0"
    shutil.copytree(_DEMO_DIR, target)
    return root


async def test_import_rejects_missing_alt_description(tmp_path: Path) -> None:
    root = _copy_demo_benchmark(tmp_path)
    case_path = root / "demo" / "0.1.0" / "cases" / "case_01.yaml"
    case_path.write_text(
        case_path.read_text(encoding="utf-8").replace(
            "alt_description: Bar chart titled Quarterly Revenue (USD Millions, 2025) "
            "showing Q1=120M, Q2=145M, Q3=138M, Q4=175M.",
            'alt_description: "   "',
        ),
        encoding="utf-8",
    )
    service = _build_service(tmp_path, root)

    with pytest.raises(ValidationDomainError, match="alt_description"):
        await service.import_benchmark("demo/0.1.0")


async def test_import_rejects_unknown_dimension(tmp_path: Path) -> None:
    root = _copy_demo_benchmark(tmp_path)
    case_path = root / "demo" / "0.1.0" / "cases" / "case_01.yaml"
    case_path.write_text(
        case_path.read_text(encoding="utf-8").replace(
            "dimensions: [task_correctness, groundedness, completeness]",
            "dimensions: [nonexistent_dim]",
        ),
        encoding="utf-8",
    )
    service = _build_service(tmp_path, root)

    with pytest.raises(ValidationDomainError, match="nonexistent_dim"):
        await service.import_benchmark("demo/0.1.0")


async def test_import_rejects_parent_traversal_asset_path(tmp_path: Path) -> None:
    root = _copy_demo_benchmark(tmp_path)
    case_path = root / "demo" / "0.1.0" / "cases" / "case_01.yaml"
    case_path.write_text(
        case_path.read_text(encoding="utf-8").replace(
            "path: assets/q1_q4_revenue.png",
            "path: ../../secret.png",
        ),
        encoding="utf-8",
    )
    service = _build_service(tmp_path, root)

    with pytest.raises(ValidationDomainError, match="traversal"):
        await service.import_benchmark("demo/0.1.0")


async def test_import_rejects_missing_manifest_empty_cases_and_duplicate_key(
    tmp_path: Path,
) -> None:
    root = _copy_demo_benchmark(tmp_path)
    service = _build_service(tmp_path, root)

    with pytest.raises(ValidationDomainError, match="limit must be between"):
        await service.list_cases(uuid4(), limit=0)

    # Duplicate case_key
    c2 = root / "demo" / "0.1.0" / "cases" / "case_02.yaml"
    c2.write_text(
        c2.read_text(encoding="utf-8").replace("case_key: demo-002", "case_key: demo-001"),
        encoding="utf-8",
    )
    with pytest.raises(ValidationDomainError, match="Duplicate case_key"):
        await service.import_benchmark("demo/0.1.0")

    # Missing cases directory
    shutil.rmtree(root / "demo" / "0.1.0" / "cases")
    with pytest.raises(ValidationDomainError, match="cases/"):
        await service.import_benchmark("demo/0.1.0")

    # Missing benchmark.yaml
    (root / "demo" / "0.1.0" / "benchmark.yaml").unlink()
    with pytest.raises(ValidationDomainError, match=r"benchmark\.yaml"):
        await service.import_benchmark("demo/0.1.0")


async def test_service_read_methods(tmp_path: Path) -> None:
    service = _build_service(tmp_path, _DEMO_DIR.parents[1])
    detail = await service.import_benchmark("demo/0.1.0")

    assert (await service.list_benchmarks())[0].slug == "demo"
    assert (await service.list_versions("demo"))[0].version == "0.1.0"
    assert (await service.get_version(detail.id)).id == detail.id


def test_cli_import_success() -> None:
    def _close_and_return(coro: object) -> str:
        close = getattr(coro, "close", None)
        if callable(close):
            close()
        return '{"slug": "demo"}'

    runner = CliRunner()
    with (
        patch("evalbench.cli.load_settings") as mock_settings,
        patch("evalbench.cli.asyncio.run", side_effect=_close_and_return),
    ):
        mock_settings.return_value.log_level = "INFO"
        ok = runner.invoke(cli_app, ["import", "demo/0.1.0"])
    assert ok.exit_code == 0
    assert "demo" in ok.output


def test_cli_normalize_relative_path_and_error_exit(tmp_path: Path) -> None:
    root = tmp_path / "benchmarks"
    assert _normalize_relative_path(Path("benchmarks/demo/0.1.0"), root) == "demo/0.1.0"
    assert _normalize_relative_path(root / "demo" / "0.1.0", root) == "demo/0.1.0"

    runner = CliRunner()
    with patch("evalbench.cli.load_settings") as mock_settings:
        mock_settings.side_effect = ValidationDomainError("boom")
        result = runner.invoke(cli_app, ["import", "demo/0.1.0"])
    assert result.exit_code == 1
    assert "boom" in result.output
