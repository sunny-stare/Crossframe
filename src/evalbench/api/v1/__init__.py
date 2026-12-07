"""Version 1 REST API routers."""

from __future__ import annotations

from fastapi import APIRouter

from evalbench.api.v1.benchmarks import router as benchmarks_router
from evalbench.api.v1.health import router as health_router

router = APIRouter(prefix="/api/v1")
router.include_router(health_router)
router.include_router(benchmarks_router)
