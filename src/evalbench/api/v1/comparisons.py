"""Run comparison and regression findings endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from evalbench.api.deps import get_comparison_service, require_api_key
from evalbench.schemas.comparison import (
    ComparisonCreateRequest,
    ComparisonDTO,
    FindingKind,
    PaginatedComparisons,
    PaginatedFindings,
)
from evalbench.services.comparison_service import ComparisonService

router = APIRouter(prefix="/comparisons", tags=["comparisons"])


@router.post(
    "",
    response_model=ComparisonDTO,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
)
async def create_comparison(
    body: ComparisonCreateRequest,
    service: Annotated[ComparisonService, Depends(get_comparison_service)],
) -> ComparisonDTO:
    """Compare a candidate run against a baseline run on the same benchmark version."""
    return await service.create_comparison(body)


@router.get("", response_model=PaginatedComparisons)
async def list_comparisons(
    service: Annotated[ComparisonService, Depends(get_comparison_service)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> PaginatedComparisons:
    """List persisted comparisons newest-first with cursor pagination."""
    return await service.list_comparisons(limit=limit, cursor=cursor)


@router.get("/{comparison_id}", response_model=ComparisonDTO)
async def get_comparison(
    comparison_id: UUID,
    service: Annotated[ComparisonService, Depends(get_comparison_service)],
) -> ComparisonDTO:
    """Retrieve a comparison header and aggregate summary."""
    return await service.get_comparison(comparison_id)


@router.get("/{comparison_id}/findings", response_model=PaginatedFindings)
async def list_comparison_findings(
    comparison_id: UUID,
    service: Annotated[ComparisonService, Depends(get_comparison_service)],
    *,
    kind: Annotated[FindingKind | None, Query()] = None,
    dimension_key: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> PaginatedFindings:
    """List cursor-paginated paired findings for a comparison."""
    return await service.list_findings(
        comparison_id,
        kind=kind,
        dimension_key=dimension_key,
        limit=limit,
        cursor=cursor,
    )
