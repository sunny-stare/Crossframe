"""Benchmark run execution, status, results, cancel, and resume endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status

from evalbench.api.deps import get_run_service, require_api_key
from evalbench.schemas.run import (
    PaginatedRunResults,
    PaginatedRuns,
    RunAcceptedResponse,
    RunCreateRequest,
    RunDTO,
    RunResultStatus,
)
from evalbench.services.run_service import RunService

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post(
    "",
    response_model=RunAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_api_key)],
)
async def create_run(
    body: RunCreateRequest,
    service: Annotated[RunService, Depends(get_run_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RunAcceptedResponse:
    """Queue and start a benchmark run against a frozen version."""
    return await service.start_run(body, idempotency_key=idempotency_key)


@router.get("", response_model=PaginatedRuns)
async def list_runs(
    service: Annotated[RunService, Depends(get_run_service)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> PaginatedRuns:
    """List runs ordered newest-first with cursor pagination."""
    return await service.list_runs(limit=limit, cursor=cursor)


@router.get("/{run_id}", response_model=RunDTO)
async def get_run(
    run_id: UUID,
    service: Annotated[RunService, Depends(get_run_service)],
) -> RunDTO:
    """Retrieve run metadata, progress, and reproducibility snapshot."""
    return await service.get_run(run_id)


@router.get("/{run_id}/results", response_model=PaginatedRunResults)
async def list_run_results(
    run_id: UUID,
    service: Annotated[RunService, Depends(get_run_service)],
    *,
    result_status: Annotated[RunResultStatus | None, Query(alias="status")] = None,
    category: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> PaginatedRunResults:
    """List paginated case execution results for a run."""
    return await service.list_run_results(
        run_id,
        status=result_status,
        category=category,
        limit=limit,
        cursor=cursor,
    )


@router.post(
    "/{run_id}/cancel",
    response_model=RunDTO,
    dependencies=[Depends(require_api_key)],
)
async def cancel_run(
    run_id: UUID,
    service: Annotated[RunService, Depends(get_run_service)],
) -> RunDTO:
    """Cancel an active or queued run while preserving already-completed results."""
    return await service.cancel_run(run_id)


@router.post(
    "/{run_id}/resume",
    response_model=RunAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_api_key)],
)
async def resume_run(
    run_id: UUID,
    service: Annotated[RunService, Depends(get_run_service)],
) -> RunAcceptedResponse:
    """Resume a failed/cancelled run for missing, errored, or timed-out cases."""
    return await service.resume_run(run_id)
