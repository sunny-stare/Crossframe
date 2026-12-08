"""Version 1 REST API routers."""

from __future__ import annotations

from fastapi import APIRouter

from evalbench.api.v1.benchmarks import router as benchmarks_router
from evalbench.api.v1.comparisons import router as comparisons_router
from evalbench.api.v1.exports import router as exports_router
from evalbench.api.v1.health import router as health_router
from evalbench.api.v1.models import router as models_router
from evalbench.api.v1.reviews import router as reviews_router
from evalbench.api.v1.runs import router as runs_router

router = APIRouter(prefix="/api/v1")
router.include_router(health_router)
router.include_router(benchmarks_router)
router.include_router(models_router)
router.include_router(runs_router)
router.include_router(reviews_router)
router.include_router(comparisons_router)
router.include_router(exports_router)
