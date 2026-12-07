"""PostgreSQL repository for benchmarks, versions, test cases, and rubrics."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import selectinload

from evalbench.db.models.benchmark import (
    Benchmark,
    BenchmarkVersion,
    RubricDimension,
    TestCase,
    TestCaseAsset,
)
from evalbench.errors import ConflictError, NotFoundError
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

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from evalbench.db.session import DatabaseManager


def _to_version_summary(row: BenchmarkVersion, slug: str) -> BenchmarkVersionSummary:
    return BenchmarkVersionSummary(
        id=row.id,
        benchmark_id=row.benchmark_id,
        benchmark_slug=slug,
        version=row.version,
        status=row.status,
        content_hash=row.content_hash,
        frozen_at=row.frozen_at,
        created_at=row.created_at,
    )


def _to_case_dto(row: TestCase) -> TestCaseDTO:
    assets = tuple(
        TestCaseAssetDTO(
            id=asset.id,
            ordinal=asset.ordinal,
            modality=asset.modality,
            uri=asset.uri,
            sha256=asset.sha256,
            mime_type=asset.mime_type,
            alt_description=asset.alt_description,
        )
        for asset in sorted(row.assets, key=lambda item: item.ordinal)
    )
    return TestCaseDTO(
        id=row.id,
        case_key=row.case_key,
        title=row.title,
        category=row.category,
        difficulty=row.difficulty,
        prompt_text=row.prompt_text,
        expected_behavior=row.expected_behavior,
        reference_answer=row.reference_answer,
        safety_relevant=row.safety_relevant,
        authored_by=row.authored_by,
        metadata=row.case_metadata,
        assets=assets,
    )


def _to_rubric_dto(row: RubricDimension) -> RubricDimensionDTO:
    return RubricDimensionDTO(
        id=row.id,
        key=row.key,
        name=row.name,
        description=row.description,
        scale_min=row.scale_min,
        scale_max=row.scale_max,
        pass_threshold=row.pass_threshold,
        scoring_guide=row.scoring_guide,
        applies_to=row.applies_to,
    )


class BenchmarkRepository:
    """SQLAlchemy repository encapsulating all benchmark registry persistence."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    async def upsert_import(self, payload: BenchmarkImportPayload) -> BenchmarkVersionDetail:
        """Persist a validated benchmark import idempotently inside one transaction."""
        async with self._db.session() as session, session.begin():
            benchmark = await self._get_or_create_benchmark(session, payload)
            existing = await self._find_version(session, benchmark.id, payload.benchmark.version)
            if existing is not None:
                if existing.content_hash == payload.content_hash:
                    return await self._build_version_detail(session, existing, benchmark.slug)
                if existing.status == BenchmarkVersionStatus.FROZEN:
                    raise ConflictError(
                        f"Frozen version {benchmark.slug}@{existing.version} cannot be modified."
                    )
                await self._clear_version_children(session, existing.id)
                existing.inclusion_criteria = payload.benchmark.inclusion_criteria
                existing.content_hash = payload.content_hash
                version_row = existing
            else:
                version_row = BenchmarkVersion(
                    benchmark_id=benchmark.id,
                    version=payload.benchmark.version,
                    status=BenchmarkVersionStatus.DRAFT,
                    inclusion_criteria=payload.benchmark.inclusion_criteria,
                    content_hash=payload.content_hash,
                )
                session.add(version_row)
                await session.flush()

            await self._insert_children(session, version_row.id, payload)
            await session.flush()
            return await self._build_version_detail(session, version_row, benchmark.slug)

    async def freeze_version(
        self, version_id: UUID, *, frozen_at: datetime
    ) -> BenchmarkVersionDetail:
        """Transition a draft benchmark version to immutable frozen status."""
        async with self._db.session() as session, session.begin():
            stmt = (
                select(BenchmarkVersion)
                .options(selectinload(BenchmarkVersion.benchmark))
                .where(BenchmarkVersion.id == version_id)
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"Benchmark version {version_id} not found.")
            if row.status == BenchmarkVersionStatus.FROZEN:
                raise ConflictError(f"Benchmark version {version_id} is already frozen.")
            detail = await self._build_version_detail(session, row, row.benchmark.slug)
            if detail.case_count < 1 or detail.rubric_count < 1:
                raise ConflictError("Cannot freeze a version without cases and rubric dimensions.")
            row.status = BenchmarkVersionStatus.FROZEN
            row.frozen_at = frozen_at
            await session.flush()
            return await self._build_version_detail(session, row, row.benchmark.slug)

    async def list_benchmarks(self) -> tuple[BenchmarkSummary, ...]:
        """List all registered benchmarks ordered by slug."""
        async with self._db.session() as session:
            rows = (await session.execute(select(Benchmark).order_by(Benchmark.slug))).scalars()
            return tuple(
                BenchmarkSummary(
                    id=row.id,
                    slug=row.slug,
                    name=row.name,
                    description=row.description,
                    created_at=row.created_at,
                )
                for row in rows
            )

    async def list_versions(self, slug: str) -> tuple[BenchmarkVersionSummary, ...]:
        """List all versions belonging to a benchmark slug."""
        async with self._db.session() as session:
            benchmark = (
                await session.execute(select(Benchmark).where(Benchmark.slug == slug))
            ).scalar_one_or_none()
            if benchmark is None:
                raise NotFoundError(f"Benchmark {slug!r} not found.")
            stmt = (
                select(BenchmarkVersion)
                .where(BenchmarkVersion.benchmark_id == benchmark.id)
                .order_by(BenchmarkVersion.created_at)
            )
            rows = (await session.execute(stmt)).scalars()
            return tuple(_to_version_summary(row, benchmark.slug) for row in rows)

    async def get_version(self, version_id: UUID) -> BenchmarkVersionDetail:
        """Fetch detailed metadata and counts for a benchmark version."""
        async with self._db.session() as session:
            stmt = (
                select(BenchmarkVersion)
                .options(selectinload(BenchmarkVersion.benchmark))
                .where(BenchmarkVersion.id == version_id)
            )
            row = (await session.execute(stmt)).scalar_one_or_none()
            if row is None:
                raise NotFoundError(f"Benchmark version {version_id} not found.")
            return await self._build_version_detail(session, row, row.benchmark.slug)

    async def list_cases(
        self, version_id: UUID, *, limit: int, cursor: str | None
    ) -> PaginatedTestCases:
        """Return cursor-paginated test cases for a benchmark version."""
        async with self._db.session() as session:
            await self._ensure_version_exists(session, version_id)
            stmt = (
                select(TestCase)
                .options(selectinload(TestCase.assets))
                .where(TestCase.benchmark_version_id == version_id)
            )
            if cursor is not None:
                stmt = stmt.where(TestCase.case_key > cursor)
            stmt = stmt.order_by(TestCase.case_key).limit(limit + 1)
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > limit
            page = rows[:limit]
            next_cursor = page[-1].case_key if has_more and page else None
            return PaginatedTestCases(
                items=tuple(_to_case_dto(row) for row in page),
                next_cursor=next_cursor,
            )

    async def get_rubric(self, version_id: UUID) -> tuple[RubricDimensionDTO, ...]:
        """Return all rubric dimensions for a benchmark version ordered by key."""
        async with self._db.session() as session:
            await self._ensure_version_exists(session, version_id)
            stmt = (
                select(RubricDimension)
                .where(RubricDimension.benchmark_version_id == version_id)
                .order_by(RubricDimension.key)
            )
            rows = (await session.execute(stmt)).scalars()
            return tuple(_to_rubric_dto(row) for row in rows)

    async def update_case_prompt(self, version_id: UUID, case_key: str, prompt_text: str) -> None:
        """Update a draft case prompt; raises ConflictError if version is frozen."""
        try:
            async with self._db.session() as session, session.begin():
                version_row = (
                    await session.execute(
                        select(BenchmarkVersion).where(BenchmarkVersion.id == version_id)
                    )
                ).scalar_one_or_none()
                if version_row is None:
                    raise NotFoundError(f"Benchmark version {version_id} not found.")
                if version_row.status == BenchmarkVersionStatus.FROZEN:
                    raise ConflictError(f"Benchmark version {version_id} is frozen and immutable.")
                case_row = (
                    await session.execute(
                        select(TestCase).where(
                            TestCase.benchmark_version_id == version_id,
                            TestCase.case_key == case_key,
                        )
                    )
                ).scalar_one_or_none()
                if case_row is None:
                    raise NotFoundError(f"Case {case_key!r} not found.")
                case_row.prompt_text = prompt_text
        except DBAPIError as exc:
            raise ConflictError("Frozen benchmark version is immutable.") from exc

    async def _get_or_create_benchmark(
        self, session: AsyncSession, payload: BenchmarkImportPayload
    ) -> Benchmark:
        meta = payload.benchmark
        existing = (
            await session.execute(select(Benchmark).where(Benchmark.slug == meta.slug))
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        row = Benchmark(slug=meta.slug, name=meta.name, description=meta.description)
        session.add(row)
        await session.flush()
        return row

    async def _find_version(
        self, session: AsyncSession, benchmark_id: UUID, version: str
    ) -> BenchmarkVersion | None:
        stmt = select(BenchmarkVersion).where(
            BenchmarkVersion.benchmark_id == benchmark_id,
            BenchmarkVersion.version == version,
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def _clear_version_children(self, session: AsyncSession, version_id: UUID) -> None:
        case_ids = select(TestCase.id).where(TestCase.benchmark_version_id == version_id)
        await session.execute(delete(TestCaseAsset).where(TestCaseAsset.test_case_id.in_(case_ids)))
        await session.execute(delete(TestCase).where(TestCase.benchmark_version_id == version_id))
        await session.execute(
            delete(RubricDimension).where(RubricDimension.benchmark_version_id == version_id)
        )

    async def _insert_children(
        self, session: AsyncSession, version_id: UUID, payload: BenchmarkImportPayload
    ) -> None:
        for dim in payload.benchmark.rubric:
            session.add(
                RubricDimension(
                    benchmark_version_id=version_id,
                    key=dim.key,
                    name=dim.name,
                    description=dim.description,
                    scale_min=dim.scale_min,
                    scale_max=dim.scale_max,
                    pass_threshold=dim.pass_threshold,
                    scoring_guide=dim.scoring_guide,
                    applies_to=dim.applies_to,
                )
            )
        for case in payload.cases:
            case_row = TestCase(
                benchmark_version_id=version_id,
                case_key=case.case_key,
                title=case.title,
                category=case.category,
                difficulty=case.difficulty,
                prompt_text=case.prompt_text,
                expected_behavior=case.expected_behavior,
                reference_answer=case.reference_answer,
                safety_relevant=case.safety_relevant,
                authored_by=case.authored_by,
                case_metadata=case.metadata,
            )
            session.add(case_row)
            await session.flush()
            for asset in case.assets:
                session.add(
                    TestCaseAsset(
                        test_case_id=case_row.id,
                        ordinal=asset.ordinal,
                        modality=asset.modality,
                        uri=asset.uri,
                        sha256=asset.sha256,
                        mime_type=asset.mime_type,
                        alt_description=asset.alt_description,
                    )
                )

    async def _ensure_version_exists(self, session: AsyncSession, version_id: UUID) -> None:
        exists = (
            await session.execute(
                select(BenchmarkVersion.id).where(BenchmarkVersion.id == version_id)
            )
        ).scalar_one_or_none()
        if exists is None:
            raise NotFoundError(f"Benchmark version {version_id} not found.")

    async def _build_version_detail(
        self, session: AsyncSession, row: BenchmarkVersion, slug: str
    ) -> BenchmarkVersionDetail:
        case_count = (
            await session.execute(
                select(func.count())
                .select_from(TestCase)
                .where(TestCase.benchmark_version_id == row.id)
            )
        ).scalar_one()
        rubric_count = (
            await session.execute(
                select(func.count())
                .select_from(RubricDimension)
                .where(RubricDimension.benchmark_version_id == row.id)
            )
        ).scalar_one()
        return BenchmarkVersionDetail(
            id=row.id,
            benchmark_id=row.benchmark_id,
            benchmark_slug=slug,
            version=row.version,
            status=row.status,
            content_hash=row.content_hash,
            frozen_at=row.frozen_at,
            created_at=row.created_at,
            inclusion_criteria=row.inclusion_criteria,
            case_count=int(case_count),
            rubric_count=int(rubric_count),
        )
