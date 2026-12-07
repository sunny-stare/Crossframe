"""Benchmark registry REST endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from evalbench.api.deps import get_benchmark_service, require_api_key
from evalbench.schemas.benchmark import (
    BenchmarkImportRequest,
    BenchmarkSummary,
    BenchmarkVersionDetail,
    BenchmarkVersionSummary,
    PaginatedTestCases,
    RubricDimensionDTO,
)
from evalbench.services.benchmark_service import BenchmarkService

router = APIRouter(tags=["benchmarks"])


@router.post(
    "/benchmarks/import",
    response_model=BenchmarkVersionDetail,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
)
async def import_benchmark(
    body: BenchmarkImportRequest,
    service: Annotated[BenchmarkService, Depends(get_benchmark_service)],
) -> BenchmarkVersionDetail:
    """Import a benchmark directory as a draft version (idempotent on same content)."""
    return await service.import_benchmark(body.path)


@router.get("/benchmarks", response_model=list[BenchmarkSummary])
async def list_benchmarks(
    service: Annotated[BenchmarkService, Depends(get_benchmark_service)],
) -> tuple[BenchmarkSummary, ...]:
    """List all registered benchmarks."""
    return await service.list_benchmarks()


@router.get("/benchmarks/{slug}/versions", response_model=list[BenchmarkVersionSummary])
async def list_benchmark_versions(
    slug: str,
    service: Annotated[BenchmarkService, Depends(get_benchmark_service)],
) -> tuple[BenchmarkVersionSummary, ...]:
    """List all versions for a benchmark slug."""
    return await service.list_versions(slug)


@router.get("/benchmark-versions/{version_id}", response_model=BenchmarkVersionDetail)
async def get_benchmark_version(
    version_id: UUID,
    service: Annotated[BenchmarkService, Depends(get_benchmark_service)],
) -> BenchmarkVersionDetail:
    """Retrieve benchmark version metadata and counts."""
    return await service.get_version(version_id)


@router.get("/benchmark-versions/{version_id}/cases", response_model=PaginatedTestCases)
async def list_benchmark_cases(
    version_id: UUID,
    service: Annotated[BenchmarkService, Depends(get_benchmark_service)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> PaginatedTestCases:
    """List cursor-paginated test cases for a benchmark version."""
    return await service.list_cases(version_id, limit=limit, cursor=cursor)


@router.get(
    "/benchmark-versions/{version_id}/rubric",
    response_model=list[RubricDimensionDTO],
)
async def get_benchmark_rubric(
    version_id: UUID,
    service: Annotated[BenchmarkService, Depends(get_benchmark_service)],
) -> tuple[RubricDimensionDTO, ...]:
    """Retrieve rubric dimensions for a benchmark version."""
    return await service.get_rubric(version_id)


@router.post(
    "/benchmark-versions/{version_id}/freeze",
    response_model=BenchmarkVersionDetail,
    dependencies=[Depends(require_api_key)],
)
async def freeze_benchmark_version(
    version_id: UUID,
    service: Annotated[BenchmarkService, Depends(get_benchmark_service)],
) -> BenchmarkVersionDetail:
    """Freeze a draft benchmark version, locking its cases and rubric immutably."""
    return await service.freeze_version(version_id)
