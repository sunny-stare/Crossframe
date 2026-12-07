"""Liveness and readiness endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends

from evalbench.api.deps import get_health_service
from evalbench.schemas.common import HealthResponse
from evalbench.services.health import HealthService

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", response_model=HealthResponse)
async def health_live(
    service: Annotated[HealthService, Depends(get_health_service)],
) -> HealthResponse:
    """Report process liveness without external dependency checks."""
    return await service.check_live()


@router.get("/ready", response_model=HealthResponse)
async def health_ready(
    service: Annotated[HealthService, Depends(get_health_service)],
) -> HealthResponse:
    """Verify PostgreSQL readiness before reporting service healthy."""
    return await service.check_ready()
