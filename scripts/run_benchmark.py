"""Reproducible benchmark runner script: import/freeze -> run -> optional score."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError

from evalbench.clock import UtcClock
from evalbench.config import load_settings, resolve_env_secret
from evalbench.db.session import DatabaseManager
from evalbench.errors import EvalBenchError, ValidationDomainError
from evalbench.logging import configure_logging
from evalbench.repositories.benchmark_repo import BenchmarkRepository
from evalbench.repositories.evaluation_repo import EvaluationRepository
from evalbench.repositories.run_repo import RunRepository
from evalbench.schemas.benchmark import BenchmarkVersionStatus
from evalbench.schemas.evaluation import ScoreRunRequest
from evalbench.schemas.run import (
    ModelConfigCreate,
    ModelParams,
    RunCaseFilter,
    RunCliConfig,
    RunCreateRequest,
)
from evalbench.services.benchmark_service import BenchmarkService
from evalbench.services.run_service import RunService
from evalbench.services.scoring_service import ScoringService
from evalbench.storage.assets import LocalAssetStore


def load_run_config(config_path: Path) -> RunCliConfig:
    """Parse and validate a YAML run config file."""
    try:
        loaded: object = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        return RunCliConfig.model_validate(loaded)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ValidationDomainError(f"Invalid run config {config_path}: {exc}") from exc


async def execute_from_config(
    cfg: RunCliConfig,
    *,
    score: bool = True,
    enable_llm_judge: bool = False,
) -> dict[str, object]:
    """Import/freeze benchmark, register model config, execute run, and optionally score."""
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
        version = await bench_svc.import_benchmark(cfg.benchmark_path)
        if cfg.freeze_if_draft and version.status == BenchmarkVersionStatus.DRAFT:
            version = await bench_svc.freeze_version(version.id)

        run_svc = RunService(
            repo=RunRepository(db),
            asset_store=asset_store,
            clock=clock,
            secret_resolver=resolve_env_secret,
        )
        model_cfg = await run_svc.register_model_config(
            ModelConfigCreate(
                name=cfg.model.name,
                provider=cfg.model.provider,
                model_id=cfg.model.model_id,
                params=ModelParams(
                    temperature=cfg.model.temperature,
                    max_tokens=cfg.model.max_tokens,
                    seed=cfg.model.seed,
                    top_p=cfg.model.top_p,
                    base_url=cfg.model.base_url,
                    api_key_env=cfg.model.api_key_env,
                ),
                price_input_per_mtok=cfg.model.price_input_per_mtok,
                price_output_per_mtok=cfg.model.price_output_per_mtok,
            )
        )
        case_filter = (
            RunCaseFilter(categories=cfg.categories, limit=cfg.limit)
            if cfg.categories or cfg.limit is not None
            else None
        )
        accepted = await run_svc.start_run(
            RunCreateRequest(
                benchmark_version_id=version.id,
                model_config_id=model_cfg.id,
                concurrency=cfg.concurrency,
                case_filter=case_filter,
                seed=cfg.seed,
                timeout_s=cfg.timeout_s,
            ),
            schedule_background=False,
        )
        completed = await run_svc.execute_run(accepted.id)
        out: dict[str, object] = {
            "run_id": str(completed.id),
            "benchmark_version_id": str(version.id),
            "status": completed.status.value,
            "completed_cases": completed.completed_cases,
            "total_cases": completed.total_cases,
            "total_cost_usd": str(completed.total_cost_usd),
        }
        if score:
            scoring_svc = ScoringService(
                repo=EvaluationRepository(db),
                asset_store=asset_store,
                secret_resolver=resolve_env_secret,
            )
            scored = await scoring_svc.score_run(
                completed.id,
                ScoreRunRequest(enable_llm_judge=enable_llm_judge),
            )
            out["evaluations_written"] = scored.evaluations_written
        return out
    finally:
        await db.dispose()


def main() -> int:
    """CLI entrypoint for reproducible benchmark execution."""
    parser = argparse.ArgumentParser(description="Run a benchmark from YAML config.")
    parser.add_argument("--config", "-c", type=Path, required=True, help="Path to YAML config.")
    parser.add_argument("--no-score", action="store_true", help="Skip automated scoring.")
    parser.add_argument("--enable-llm-judge", action="store_true", help="Enable LLM judge.")
    args = parser.parse_args()

    try:
        cfg = load_run_config(args.config)
        summary = asyncio.run(
            execute_from_config(
                cfg,
                score=not args.no_score,
                enable_llm_judge=args.enable_llm_judge,
            )
        )
    except EvalBenchError as exc:
        sys.stderr.write(f"Error [{exc.code}]: {exc.message}\n")
        return 1

    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
