"""Streamed JSON and CSV export endpoints for runs and comparisons."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from evalbench.api.deps import get_export_service
from evalbench.schemas.export import ExportFormat
from evalbench.services.export_service import ExportService

router = APIRouter(tags=["exports"])


@router.get("/runs/{run_id}/export")
async def export_run(
    run_id: UUID,
    service: Annotated[ExportService, Depends(get_export_service)],
    export_format: Annotated[ExportFormat, Query(alias="format")] = ExportFormat.JSON,
) -> StreamingResponse:
    """Stream a complete run evaluation report as JSON or CSV."""
    payload = await service.build_run_export(run_id)
    if export_format == ExportFormat.CSV:
        return StreamingResponse(
            service.iter_run_export_csv(payload),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="run-{run_id}.csv"'},
        )
    return StreamingResponse(
        service.iter_run_export_json(payload),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="run-{run_id}.json"'},
    )


@router.get("/comparisons/{comparison_id}/export")
async def export_comparison(
    comparison_id: UUID,
    service: Annotated[ExportService, Depends(get_export_service)],
    export_format: Annotated[ExportFormat, Query(alias="format")] = ExportFormat.JSON,
) -> StreamingResponse:
    """Stream a paired comparison regression report as JSON or CSV."""
    payload = await service.build_comparison_export(comparison_id)
    if export_format == ExportFormat.CSV:
        return StreamingResponse(
            service.iter_comparison_export_csv(payload),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="comparison-{comparison_id}.csv"'
            },
        )
    return StreamingResponse(
        service.iter_comparison_export_json(payload),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="comparison-{comparison_id}.json"'},
    )
