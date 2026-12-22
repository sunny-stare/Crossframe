"""Seed a local or demo PostgreSQL instance deterministically without live API calls."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from evalbench.adapters.fake import FakeAdapter
from evalbench.clock import UtcClock
from evalbench.config import load_settings, resolve_env_secret
from evalbench.db.session import DatabaseManager
from evalbench.logging import configure_logging
from evalbench.repositories.benchmark_repo import BenchmarkRepository
from evalbench.repositories.comparison_repo import ComparisonRepository
from evalbench.repositories.evaluation_repo import EvaluationRepository
from evalbench.repositories.run_repo import RunRepository
from evalbench.schemas.benchmark import BenchmarkVersionStatus
from evalbench.schemas.comparison import ComparisonCreateRequest, EvaluatorBasis
from evalbench.schemas.evaluation import ScoreRunRequest
from evalbench.schemas.run import ModelConfigCreate, ModelParams, RunCreateRequest, RunStatus
from evalbench.services.benchmark_service import BenchmarkService
from evalbench.services.comparison_service import ComparisonService
from evalbench.services.run_service import RunService
from evalbench.services.scoring_service import ScoringService
from evalbench.storage.assets import LocalAssetStore


async def seed_demo_database(benchmark_path: str = "demo/0.1.0") -> dict[str, str]:
    """Import/freeze benchmark, run two FakeAdapter baselines, score, and compare."""
    settings = load_settings()
    configure_logging(settings.log_level)
    db = DatabaseManager(settings.database_url.get_secret_value())
    asset_store = LocalAssetStore(settings.assets_root)
    clock = UtcClock()

    try:
        bench_svc = BenchmarkService(
            repo=BenchmarkRepository(db),
            asset_store=asset_store,
            clock=clock,
            benchmarks_root=settings.benchmarks_root,
        )
        version = await bench_svc.import_benchmark(benchmark_path)
        if version.status == BenchmarkVersionStatus.DRAFT:
            version = await bench_svc.freeze_version(version.id)

        run_svc = RunService(
            repo=RunRepository(db),
            asset_store=asset_store,
            clock=clock,
            secret_resolver=resolve_env_secret,
            adapter_override=FakeAdapter(),
        )
        base_cfg = await run_svc.register_model_config(
            ModelConfigCreate(
                name="chart-qa-baseline",
                provider="fake",
                model_id="vlm-baseline-2026",
                params=ModelParams(temperature=0.0, max_tokens=256, seed=1234),
            )
        )
        cand_cfg = await run_svc.register_model_config(
            ModelConfigCreate(
                name="chart-qa-candidate",
                provider="fake",
                model_id="vlm-candidate-2026",
                params=ModelParams(temperature=0.0, max_tokens=512, seed=1234),
            )
        )

        base_run = await run_svc.start_run(
            RunCreateRequest(benchmark_version_id=version.id, model_config_id=base_cfg.id),
            idempotency_key=f"seed-base-{version.id}",
            schedule_background=False,
        )
        if base_run.status != RunStatus.COMPLETED:
            await run_svc.execute_run(base_run.id)

        cand_run = await run_svc.start_run(
            RunCreateRequest(benchmark_version_id=version.id, model_config_id=cand_cfg.id),
            idempotency_key=f"seed-cand-{version.id}",
            schedule_background=False,
        )
        if cand_run.status != RunStatus.COMPLETED:
            await run_svc.execute_run(cand_run.id)

        scoring_svc = ScoringService(
            repo=EvaluationRepository(db),
            asset_store=asset_store,
            secret_resolver=resolve_env_secret,
        )
        await scoring_svc.score_run(base_run.id, ScoreRunRequest(enable_llm_judge=False))
        await scoring_svc.score_run(cand_run.id, ScoreRunRequest(enable_llm_judge=False))

        comp_svc = ComparisonService(repo=ComparisonRepository(db))
        comp = await comp_svc.create_comparison(
            ComparisonCreateRequest(
                baseline_run_id=base_run.id,
                candidate_run_id=cand_run.id,
                evaluator_basis=EvaluatorBasis.RULE,
            )
        )
        return {
            "benchmark_version_id": str(version.id),
            "baseline_run_id": str(base_run.id),
            "candidate_run_id": str(cand_run.id),
            "comparison_id": str(comp.id),
        }
    finally:
        await db.dispose()


def main() -> int:
    """CLI entrypoint for seeding demo data."""
    parser = argparse.ArgumentParser(description="Seed Crossframe demo database.")
    parser.add_argument("--benchmark-path", default="demo/0.1.0", help="Path under benchmarks/.")
    args = parser.parse_args()
    seeded = asyncio.run(seed_demo_database(args.benchmark_path))
    sys.stdout.write(json.dumps(seeded, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
