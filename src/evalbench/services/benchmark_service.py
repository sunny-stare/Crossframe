"""Business logic for importing, freezing, and querying versioned benchmarks."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Protocol

import anyio
import yaml
from pydantic import JsonValue, ValidationError

from evalbench.errors import NotFoundError, ValidationDomainError
from evalbench.schemas.benchmark import (
    BenchmarkImportPayload,
    BenchmarkSummary,
    BenchmarkVersionDetail,
    BenchmarkVersionSummary,
    BenchmarkYaml,
    CaseYaml,
    PaginatedTestCases,
    PreparedAsset,
    PreparedCase,
    RubricDimensionDTO,
)
from evalbench.storage.assets import AssetStore, guess_mime_type, resolve_safe_path

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path
    from uuid import UUID

    from evalbench.clock import Clock


class BenchmarkRepositoryProtocol(Protocol):
    """Persistence port required by BenchmarkService."""

    async def upsert_import(self, payload: BenchmarkImportPayload) -> BenchmarkVersionDetail:
        """Persist validated benchmark payload idempotently."""

    async def freeze_version(
        self, version_id: UUID, *, frozen_at: datetime
    ) -> BenchmarkVersionDetail:
        """Transition draft version to frozen."""

    async def list_benchmarks(self) -> tuple[BenchmarkSummary, ...]:
        """List all registered benchmarks."""

    async def list_versions(self, slug: str) -> tuple[BenchmarkVersionSummary, ...]:
        """List versions for a benchmark slug."""

    async def get_version(self, version_id: UUID) -> BenchmarkVersionDetail:
        """Fetch detailed benchmark version metadata."""

    async def list_cases(
        self, version_id: UUID, *, limit: int, cursor: str | None
    ) -> PaginatedTestCases:
        """Fetch cursor-paginated test cases for a benchmark version."""

    async def get_rubric(self, version_id: UUID) -> tuple[RubricDimensionDTO, ...]:
        """Fetch rubric dimensions for a benchmark version."""

    async def update_case_prompt(self, version_id: UUID, case_key: str, prompt_text: str) -> None:
        """Update a case prompt on a draft benchmark version."""


def _load_yaml_mapping(file_path: Path) -> dict[str, JsonValue]:
    try:
        raw_text = file_path.read_text(encoding="utf-8")
        loaded: object = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise ValidationDomainError(f"Failed to read YAML file {file_path.name}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValidationDomainError(f"Expected YAML mapping in {file_path.name}")
    return {str(key): value for key, value in loaded.items()}


def _compute_content_hash(benchmark: BenchmarkYaml, cases: tuple[PreparedCase, ...]) -> str:
    canonical: dict[str, JsonValue] = {
        "benchmark": benchmark.model_dump(mode="json"),
        "cases": [case.model_dump(mode="json") for case in cases],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class BenchmarkService:
    """Validates benchmark directories, stores assets, freezes versions, and serves queries."""

    def __init__(
        self,
        repo: BenchmarkRepositoryProtocol,
        asset_store: AssetStore,
        clock: Clock,
        benchmarks_root: Path,
    ) -> None:
        self._repo = repo
        self._asset_store = asset_store
        self._clock = clock
        self._benchmarks_root = benchmarks_root.resolve()

    async def import_benchmark(self, relative_path: str) -> BenchmarkVersionDetail:
        """Validate a benchmark directory under benchmarks_root and persist idempotently."""
        payload = await anyio.to_thread.run_sync(self._prepare_import_payload, relative_path)
        return await self._repo.upsert_import(payload)

    def _prepare_import_payload(self, relative_path: str) -> BenchmarkImportPayload:
        benchmark_dir = resolve_safe_path(self._benchmarks_root, relative_path)
        if not benchmark_dir.is_dir():
            raise NotFoundError(f"Benchmark directory not found: {relative_path!r}")

        benchmark_yaml = self._parse_benchmark_yaml(benchmark_dir)
        prepared_cases = self._parse_and_store_cases(benchmark_dir, benchmark_yaml)
        content_hash = _compute_content_hash(benchmark_yaml, prepared_cases)
        return BenchmarkImportPayload(
            benchmark=benchmark_yaml,
            cases=prepared_cases,
            content_hash=content_hash,
        )

    async def freeze_version(self, version_id: UUID) -> BenchmarkVersionDetail:
        """Lock a draft benchmark version so no further edits are permitted."""
        return await self._repo.freeze_version(version_id, frozen_at=self._clock.now())

    async def list_benchmarks(self) -> tuple[BenchmarkSummary, ...]:
        """List all registered benchmarks."""
        return await self._repo.list_benchmarks()

    async def list_versions(self, slug: str) -> tuple[BenchmarkVersionSummary, ...]:
        """List all versions for the specified benchmark slug."""
        return await self._repo.list_versions(slug)

    async def get_version(self, version_id: UUID) -> BenchmarkVersionDetail:
        """Fetch benchmark version metadata and counts."""
        return await self._repo.get_version(version_id)

    async def list_cases(
        self, version_id: UUID, *, limit: int = 50, cursor: str | None = None
    ) -> PaginatedTestCases:
        """Return paginated test cases for a benchmark version."""
        if limit < 1 or limit > 200:  # noqa: PLR2004
            raise ValidationDomainError("limit must be between 1 and 200.")
        return await self._repo.list_cases(version_id, limit=limit, cursor=cursor)

    async def get_rubric(self, version_id: UUID) -> tuple[RubricDimensionDTO, ...]:
        """Return rubric dimensions for a benchmark version."""
        return await self._repo.get_rubric(version_id)

    async def update_case_prompt(self, version_id: UUID, case_key: str, prompt_text: str) -> None:
        """Update a case prompt on a draft version (rejected with 409 if frozen)."""
        await self._repo.update_case_prompt(version_id, case_key, prompt_text)

    def _parse_benchmark_yaml(self, benchmark_dir: Path) -> BenchmarkYaml:
        manifest_path = resolve_safe_path(benchmark_dir, "benchmark.yaml")
        if not manifest_path.is_file():
            raise ValidationDomainError("benchmark.yaml is required.")
        raw_manifest = _load_yaml_mapping(manifest_path)
        try:
            return BenchmarkYaml.model_validate(raw_manifest)
        except ValidationError as exc:
            raise ValidationDomainError(f"Invalid benchmark.yaml: {exc}") from exc

    def _parse_and_store_cases(
        self, benchmark_dir: Path, benchmark_yaml: BenchmarkYaml
    ) -> tuple[PreparedCase, ...]:
        cases_dir = resolve_safe_path(benchmark_dir, "cases")
        if not cases_dir.is_dir():
            raise ValidationDomainError("cases/ directory is required.")
        case_files = sorted(cases_dir.glob("*.yaml"))
        if not case_files:
            raise ValidationDomainError("At least one case YAML file is required under cases/.")

        rubric_keys = {dim.key for dim in benchmark_yaml.rubric}
        seen_keys: set[str] = set()
        prepared: list[PreparedCase] = []
        for case_file in case_files:
            case_yaml = self._parse_single_case(benchmark_dir, case_file, rubric_keys)
            if case_yaml.case_key in seen_keys:
                raise ValidationDomainError(f"Duplicate case_key {case_yaml.case_key!r}")
            seen_keys.add(case_yaml.case_key)
            assets = self._store_case_assets(benchmark_dir, case_yaml)
            prepared.append(
                PreparedCase(
                    case_key=case_yaml.case_key,
                    title=case_yaml.title,
                    category=case_yaml.category,
                    difficulty=case_yaml.difficulty,
                    prompt_text=case_yaml.prompt_text,
                    expected_behavior=case_yaml.expected_behavior,
                    reference_answer=case_yaml.reference_answer,
                    safety_relevant=case_yaml.safety_relevant,
                    authored_by=case_yaml.authored_by,
                    metadata=case_yaml.metadata,
                    assets=assets,
                )
            )
        prepared.sort(key=lambda item: item.case_key)
        return tuple(prepared)

    def _parse_single_case(
        self, benchmark_dir: Path, case_file: Path, rubric_keys: set[str]
    ) -> CaseYaml:
        rel_case = case_file.relative_to(benchmark_dir).as_posix()
        safe_case_file = resolve_safe_path(benchmark_dir, rel_case)
        raw_case = _load_yaml_mapping(safe_case_file)
        try:
            parsed = CaseYaml.model_validate(raw_case)
        except ValidationError as exc:
            raise ValidationDomainError(f"Invalid case {case_file.name}: {exc}") from exc
        unknown_dims = set(parsed.dimensions) - rubric_keys
        if unknown_dims:
            unknown = ", ".join(sorted(unknown_dims))
            raise ValidationDomainError(
                f"Case {parsed.case_key!r} references unknown dimension(s): {unknown}"
            )
        return parsed

    def _store_case_assets(
        self, benchmark_dir: Path, case_yaml: CaseYaml
    ) -> tuple[PreparedAsset, ...]:
        stored: list[PreparedAsset] = []
        for ordinal, asset in enumerate(case_yaml.assets):
            asset_path = resolve_safe_path(benchmark_dir, asset.path)
            if not asset_path.is_file():
                raise ValidationDomainError(
                    f"Case {case_yaml.case_key!r} asset not found: {asset.path!r}"
                )
            data = asset_path.read_bytes()
            result = self._asset_store.put_bytes(
                data,
                extension=asset_path.suffix,
                mime_type=guess_mime_type(asset_path),
            )
            stored.append(
                PreparedAsset(
                    ordinal=ordinal,
                    modality=asset.modality,
                    uri=result.uri,
                    sha256=result.sha256,
                    mime_type=result.mime_type,
                    alt_description=asset.alt_description,
                )
            )
        return tuple(stored)
