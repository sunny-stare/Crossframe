"""Model configuration registration endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, status

from evalbench.api.deps import get_run_service, require_api_key
from evalbench.schemas.run import ModelConfigCreate, ModelConfigDTO
from evalbench.services.run_service import RunService

router = APIRouter(prefix="/model-configs", tags=["models"])


@router.post(
    "",
    response_model=ModelConfigDTO,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_api_key)],
)
async def create_model_config(
    body: ModelConfigCreate,
    service: Annotated[RunService, Depends(get_run_service)],
) -> ModelConfigDTO:
    """Register a model endpoint configuration (env var name only; never raw secrets)."""
    return await service.register_model_config(body)


@router.get("", response_model=list[ModelConfigDTO])
async def list_model_configs(
    service: Annotated[RunService, Depends(get_run_service)],
) -> tuple[ModelConfigDTO, ...]:
    """List all registered model configurations."""
    return await service.list_model_configs()
