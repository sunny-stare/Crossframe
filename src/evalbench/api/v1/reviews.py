"""Human review queue, review submission, taxonomy, agreement, and asset endpoints."""

from pathlib import Path
from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Query, Response, status

from evalbench.api.deps import get_asset_store, get_review_service, require_api_key
from evalbench.schemas.review import (
    AgreementReportResponse,
    ErrorTagDTO,
    ReviewDTO,
    ReviewerCreate,
    ReviewerDTO,
    ReviewQueueItemDTO,
    ReviewSubmitRequest,
)
from evalbench.services.review_service import ReviewService
from evalbench.storage.assets import AssetStore, guess_mime_type

router = APIRouter(tags=["reviews"])


@router.post(
    "/reviewers",
    response_model=ReviewerDTO,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
)
async def create_reviewer(
    body: ReviewerCreate,
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> ReviewerDTO:
    """Register a human reviewer."""
    return await service.create_reviewer(body)


@router.get("/reviewers", response_model=list[ReviewerDTO])
async def list_reviewers(
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> tuple[ReviewerDTO, ...]:
    """List registered reviewers."""
    return await service.list_reviewers()


@router.get("/error-tags", response_model=list[ErrorTagDTO])
async def list_error_tags(
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> tuple[ErrorTagDTO, ...]:
    """Return seeded error taxonomy tags."""
    return await service.list_error_tags()


@router.get("/review-queue", response_model=list[ReviewQueueItemDTO])
async def get_review_queue(
    reviewer_id: Annotated[UUID, Query()],
    service: Annotated[ReviewService, Depends(get_review_service)],
    *,
    blind: Annotated[bool, Query()] = True,
    benchmark_version_id: Annotated[UUID | None, Query()] = None,
    run_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
) -> tuple[ReviewQueueItemDTO, ...]:
    """Return prioritized review items (stripping model/provider identifiers in blind mode)."""
    return await service.get_review_queue(
        reviewer_id=reviewer_id,
        blind=blind,
        benchmark_version_id=benchmark_version_id,
        run_id=run_id,
        limit=limit,
    )


@router.post(
    "/reviews",
    response_model=ReviewDTO,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
)
async def submit_review(
    body: ReviewSubmitRequest,
    service: Annotated[ReviewService, Depends(get_review_service)],
) -> ReviewDTO:
    """Persist a human review, human dimension evaluations, and error tags atomically."""
    return await service.submit_review(body)


@router.get("/agreement", response_model=AgreementReportResponse)
async def get_agreement(
    benchmark_version_id: Annotated[UUID, Query()],
    service: Annotated[ReviewService, Depends(get_review_service)],
    dimension: Annotated[str | None, Query()] = None,
) -> AgreementReportResponse:
    """Compute Cohen's kappa and Krippendorff's alpha over doubly-reviewed items."""
    return await service.get_agreement(benchmark_version_id, dimension=dimension)


@router.get("/assets/{asset_uri:path}")
async def get_asset_bytes(
    asset_uri: str,
    store: Annotated[AssetStore, Depends(get_asset_store)],
) -> Response:
    """Serve stored benchmark asset bytes safely over HTTP for the UI."""
    data = await anyio.to_thread.run_sync(store.get_bytes, asset_uri)
    media_type = guess_mime_type(Path(asset_uri))
    return Response(content=data, media_type=media_type)
