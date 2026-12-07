"""Command-line entrypoint for benchmark management."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer

from evalbench.clock import UtcClock
from evalbench.config import Settings, load_settings
from evalbench.db.session import DatabaseManager
from evalbench.errors import EvalBenchError
from evalbench.logging import configure_logging
from evalbench.repositories.benchmark_repo import BenchmarkRepository
from evalbench.services.benchmark_service import BenchmarkService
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
