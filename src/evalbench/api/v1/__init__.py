"""Version 1 REST API routers."""

from __future__ import annotations

from fastapi import APIRouter

from evalbench.api.v1.health import router as health_router

router = APIRouter(prefix="/api/v1")
router.include_router(health_router)
