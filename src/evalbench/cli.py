"""Command-line entrypoint for benchmark import and execution."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated
from uuid import UUID

import typer
import yaml
from pydantic import ValidationError

from evalbench.clock import UtcClock
from evalbench.config import Settings, load_settings, resolve_env_secret
from evalbench.db.session import DatabaseManager
from evalbench.errors import EvalBenchError, ValidationDomainError
from evalbench.logging import configure_logging
from evalbench.repositories.benchmark_repo import BenchmarkRepository
from evalbench.repositories.comparison_repo import ComparisonRepository
from evalbench.repositories.export_repo import ExportRepository
from evalbench.repositories.run_repo import RunRepository
from evalbench.schemas.benchmark import BenchmarkVersionStatus
from evalbench.schemas.comparison import ComparisonCreateRequest, EvaluatorBasis
from evalbench.schemas.export import ExportFormat
from evalbench.schemas.run import (
    ModelConfigCreate,
    ModelParams,
    RunCaseFilter,
    RunCliConfig,
    RunCreateRequest,
)
from evalbench.services.benchmark_service import BenchmarkService
from evalbench.services.comparison_service import ComparisonService
from evalbench.services.export_service import ExportService
from evalbench.services.run_service import RunService
from evalbench.storage.assets import LocalAssetStore

app = typer.Typer(name="evalbench", help="Multimodal Evaluation Workbench CLI.")


@app.callback()
def main() -> None:
    """Multimodal Evaluation Workbench command-line interface."""


def _normalize_relative_path(path: Path, benchmarks_root: Path) -> str:
    if not path.is_absolute():
        parts = path.parts
        root_name = benchmarks_root.name
        if parts and parts[0] == root_name and len(parts) > 1:
            return Path(*parts[1:]).as_posix()
        return path.as_posix()
    resolved_root = benchmarks_root.resolve()
    resolved_target = path.resolve()
    if resolved_target.is_relative_to(resolved_root):
        return resolved_target.relative_to(resolved_root).as_posix()
    return path.as_posix()


def _load_run_cli_config(config_path: Path) -> RunCliConfig:
    try:
        loaded: object = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        return RunCliConfig.model_validate(loaded)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ValidationDomainError(f"Invalid run config {config_path}: {exc}") from exc


async def _run_import(path: Path, settings: Settings) -> str:
    db = DatabaseManager(settings.database_url.get_secret_value())
    try:
        service = BenchmarkService(
            repo=BenchmarkRepository(db),
            asset_store=LocalAssetStore(settings.assets_root),
            clock=UtcClock(),
            benchmarks_root=settings.benchmarks_root,
        )
        rel_path = _normalize_relative_path(path, settings.benchmarks_root)
        detail = await service.import_benchmark(rel_path)
        return detail.model_dump_json(indent=2)
    finally:
        await db.dispose()


async def _run_execute(cfg: RunCliConfig, settings: Settings) -> str:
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
        return completed.model_dump_json(indent=2)
    finally:
        await db.dispose()


@app.command("import")
def import_command(
    path: Annotated[Path, typer.Argument(help="Benchmark directory path under benchmarks/")],
) -> None:
    """Validate and import a benchmark directory as a draft version."""
    try:
        settings = load_settings()
        configure_logging(settings.log_level)
        output = asyncio.run(_run_import(path, settings))
    except EvalBenchError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(output)


@app.command("run")
def run_command(
    config: Annotated[Path, typer.Option("--config", "-c", help="Path to run YAML config")],
) -> None:
    """Import/freeze benchmark if needed, register model config, and execute run."""
    try:
        settings = load_settings()
        configure_logging(settings.log_level)
        cfg = _load_run_cli_config(config)
        output = asyncio.run(_run_execute(cfg, settings))
    except EvalBenchError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(output)


async def _run_export(
    *,
    run_id: UUID | None,
    comparison_id: UUID | None,
    export_format: ExportFormat,
    settings: Settings,
) -> str:
    db = DatabaseManager(settings.database_url.get_secret_value())
    try:
        svc = ExportService(repo=ExportRepository(db))
        if run_id is not None:
            run_payload = await svc.build_run_export(run_id)
            if export_format == ExportFormat.CSV:
                chunks = [chunk async for chunk in svc.iter_run_export_csv(run_payload)]
                return "".join(chunks)
            return run_payload.model_dump_json(indent=2)
        if comparison_id is None:
            raise ValidationDomainError("Specify either --run-id or --comparison-id.")
        comp_payload = await svc.build_comparison_export(comparison_id)
        if export_format == ExportFormat.CSV:
            chunks = [chunk async for chunk in svc.iter_comparison_export_csv(comp_payload)]
            return "".join(chunks)
        return comp_payload.model_dump_json(indent=2)
    finally:
        await db.dispose()


async def _run_regression_check(
    *,
    baseline_id: UUID,
    candidate_id: UUID,
    basis: EvaluatorBasis,
    max_regressions: int | None,
    max_pass_rate_drop: float | None,
    settings: Settings,
) -> tuple[bool, str]:
    db = DatabaseManager(settings.database_url.get_secret_value())
    try:
        svc = ComparisonService(repo=ComparisonRepository(db))
        result = await svc.check_regression(
            ComparisonCreateRequest(
                baseline_run_id=baseline_id,
                candidate_run_id=candidate_id,
                evaluator_basis=basis,
            ),
            max_regressions=max_regressions,
            max_pass_rate_drop=max_pass_rate_drop,
        )
        return result.passed, result.model_dump_json(indent=2)
    finally:
        await db.dispose()


def _parse_uuid(raw: str, label: str) -> UUID:
    try:
        return UUID(raw)
    except ValueError as exc:
        raise ValidationDomainError(f"Invalid UUID for {label}: {raw}") from exc


@app.command("export")
def export_command(
    run_id: Annotated[str | None, typer.Option("--run-id", help="Run UUID to export")] = None,
    comparison_id: Annotated[
        str | None, typer.Option("--comparison-id", help="Comparison UUID to export")
    ] = None,
    export_format: Annotated[
        ExportFormat, typer.Option("--format", "-f", help="Export format (json or csv)")
    ] = ExportFormat.JSON,
    output: Annotated[Path | None, typer.Option("--output", "-o", help="Output file path")] = None,
) -> None:
    """Export a run or comparison report as JSON or CSV."""
    if (run_id is None) == (comparison_id is None):
        typer.echo("Error: specify exactly one of --run-id or --comparison-id.", err=True)
        raise typer.Exit(code=2)
    try:
        parsed_run_id = _parse_uuid(run_id, "--run-id") if run_id is not None else None
        parsed_comp_id = (
            _parse_uuid(comparison_id, "--comparison-id") if comparison_id is not None else None
        )
        settings = load_settings()
        configure_logging(settings.log_level)
        rendered = asyncio.run(
            _run_export(
                run_id=parsed_run_id,
                comparison_id=parsed_comp_id,
                export_format=export_format,
                settings=settings,
            )
        )
    except EvalBenchError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from exc
    if output is not None:
        output.write_text(rendered, encoding="utf-8")
        typer.echo(f"Wrote export to {output}")
    else:
        typer.echo(rendered)


@app.command("regression-check")
def regression_check_command(
    baseline: Annotated[str, typer.Option("--baseline", help="Baseline run UUID")],
    candidate: Annotated[str, typer.Option("--candidate", help="Candidate run UUID")],
    basis: Annotated[
        EvaluatorBasis, typer.Option("--basis", help="Evaluator basis (rule, human, combined)")
    ] = EvaluatorBasis.RULE,
    max_regressions: Annotated[
        int | None, typer.Option("--max-regressions", help="Max allowed regressed findings")
    ] = None,
    max_pass_rate_drop: Annotated[
        float | None,
        typer.Option("--max-pass-rate-drop", help="Max allowed pass rate drop (0.0-1.0)"),
    ] = None,
) -> None:
    """Compare candidate run to baseline and exit non-zero if thresholds are breached."""
    try:
        baseline_id = _parse_uuid(baseline, "--baseline")
        candidate_id = _parse_uuid(candidate, "--candidate")
        settings = load_settings()
        configure_logging(settings.log_level)
        passed, rendered = asyncio.run(
            _run_regression_check(
                baseline_id=baseline_id,
                candidate_id=candidate_id,
                basis=basis,
                max_regressions=max_regressions,
                max_pass_rate_drop=max_pass_rate_drop,
                settings=settings,
            )
        )
    except EvalBenchError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(rendered)
    if not passed:
        raise typer.Exit(code=1)
