"""Generate Markdown + raw JSON reports exclusively from PostgreSQL rows."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from evalbench.clock import UtcClock
from evalbench.config import load_settings
from evalbench.db.session import DatabaseManager
from evalbench.logging import configure_logging
from evalbench.repositories.export_repo import ExportRepository
from evalbench.repositories.review_repo import ReviewRepository
from evalbench.services.export_service import ExportService
from evalbench.services.review_service import ReviewService

if TYPE_CHECKING:
    from evalbench.schemas.export import ComparisonExportPayload, RunExportPayload
    from evalbench.schemas.review import AgreementReportResponse


def render_markdown_report(
    *,
    run_exports: tuple[RunExportPayload, ...],
    comparison_export: ComparisonExportPayload | None = None,
    agreement: AgreementReportResponse | None = None,
    source_note: str = "Generated from PostgreSQL exports.",
) -> str:
    """Render deterministic Markdown summary tables from persisted DB export payloads."""
    lines: list[str] = [
        "# Crossframe Evaluation Report",
        "",
        f"_{source_note}_",
        "",
        "## Runs Overview",
        "",
        (
            "| Run ID | Model | Benchmark | Cases | Errors | p50 (ms) | p95 (ms) | "
            "Cost (USD) | Git SHA |"
        ),
        "|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for exp in run_exports:
        p50_v = exp.summary.latency_ms.p50
        p95_v = exp.summary.latency_ms.p95
        p50 = f"{p50_v:.1f}" if p50_v is not None else "n/a"
        p95 = f"{p95_v:.1f}" if p95_v is not None else "n/a"
        model_label = f"{exp.run.model.provider}/{exp.run.model.model_id}"
        bench_label = f"{exp.run.benchmark.slug}@{exp.run.benchmark.version}"
        lines.append(
            f"| `{exp.run.id}` | `{model_label}` | `{bench_label}` | "
            f"{exp.summary.cases} | {exp.summary.errors} | {p50} | {p95} | "
            f"{exp.summary.cost_usd} | `{exp.run.git_sha or 'n/a'}` |"
        )

    for exp in run_exports:
        lines.extend(
            [
                "",
                f"### Per-Dimension Pass Rates (`{exp.run.id}`)",
                "",
                "| Dimension | Rule | LLM Judge | Human | n |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        for dim_key, stats in sorted(exp.summary.pass_rate_by_dimension.items()):
            rule_s = f"{stats.rule:.4f}" if stats.rule is not None else "n/a"
            judge_s = f"{stats.llm_judge:.4f}" if stats.llm_judge is not None else "n/a"
            human_s = f"{stats.human:.4f}" if stats.human is not None else "n/a"
            lines.append(f"| `{dim_key}` | {rule_s} | {judge_s} | {human_s} | {stats.n} |")

    if agreement is not None and agreement.dimensions:
        lines.extend(
            [
                "",
                f"## Inter-Rater Agreement (`{agreement.benchmark_version_id}`)",
                "",
                (
                    "| Dimension | Cohen's kappa (binary) | Krippendorff's alpha (ordinal) | "
                    "Doubly-reviewed n | Raters |"
                ),
                "|---|---:|---:|---:|---:|",
            ]
        )
        for dim in agreement.dimensions:
            k_s = f"{dim.cohens_kappa:.4f}" if dim.cohens_kappa is not None else "n/a"
            a_s = f"{dim.krippendorffs_alpha:.4f}" if dim.krippendorffs_alpha is not None else "n/a"
            lines.append(
                f"| `{dim.dimension_key}` | {k_s} | {a_s} | "
                f"{dim.doubly_reviewed_n} | {dim.rater_count} |"
            )

    if comparison_export is not None:
        lines.extend(
            [
                "",
                f"## Paired Comparison (`{comparison_export.comparison.id}`)",
                "",
                f"- Baseline run: `{comparison_export.comparison.baseline_run_id}`",
                f"- Candidate run: `{comparison_export.comparison.candidate_run_id}`",
                f"- Paired cases: {comparison_export.summary.paired_cases} "
                f"(basis: `{comparison_export.summary.evaluator_basis.value}`)",
                "",
                (
                    "| Dimension | n | Baseline Pass | Candidate Pass | Mean Delta | "
                    "Regressed | Improved | McNemar p | Wilcoxon p |"
                ),
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for d in comparison_export.summary.dimensions:
            mc_s = f"{d.mcnemar_p_value:.4f}" if d.mcnemar_p_value is not None else "n/a"
            wx_s = f"{d.wilcoxon_p_value:.4f}" if d.wilcoxon_p_value is not None else "n/a"
            lines.append(
                f"| `{d.dimension_key}` | {d.paired_n} | {d.baseline_pass_rate:.4f} | "
                f"{d.candidate_pass_rate:.4f} | {d.mean_delta:+.4f} | "
                f"{d.regressed_count} | {d.improved_count} | {mc_s} | {wx_s} |"
            )
        if comparison_export.summary.tag_clusters:
            lines.extend(["", "### Failure-Tag Frequency", "", "| Tag | Count |", "|---|---:|"])
            for tc in comparison_export.summary.tag_clusters:
                lines.append(f"| `{tc.tag_key}` | {tc.count} |")

    lines.append("")
    return "\n".join(lines)


async def fetch_report_data(
    *,
    run_ids: tuple[UUID, ...],
    comparison_id: UUID | None,
    benchmark_version_id: UUID | None,
) -> tuple[
    tuple[RunExportPayload, ...],
    ComparisonExportPayload | None,
    AgreementReportResponse | None,
]:
    """Query PostgreSQL for runs, comparison, and agreement payloads."""
    settings = load_settings()
    configure_logging(settings.log_level)
    db = DatabaseManager(settings.database_url.get_secret_value())
    try:
        export_svc = ExportService(repo=ExportRepository(db))
        run_exports = tuple([await export_svc.build_run_export(rid) for rid in run_ids])
        comp_export: ComparisonExportPayload | None = None
        if comparison_id is not None:
            comp_export = await export_svc.build_comparison_export(comparison_id)
        agreement: AgreementReportResponse | None = None
        if benchmark_version_id is not None:
            review_svc = ReviewService(repo=ReviewRepository(db), clock=UtcClock())
            agreement = await review_svc.get_agreement(benchmark_version_id)
        return run_exports, comp_export, agreement
    finally:
        await db.dispose()


def write_report_artifacts(
    *,
    run_exports: tuple[RunExportPayload, ...],
    comparison_export: ComparisonExportPayload | None,
    agreement: AgreementReportResponse | None,
    out_dir: Path,
    source_note: str = "Generated from PostgreSQL exports.",
) -> Path:
    """Write raw JSON exports and generated Markdown report to out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for exp in run_exports:
        (out_dir / f"run_{exp.run.id}.json").write_text(
            exp.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
    if comparison_export is not None:
        (out_dir / f"comparison_{comparison_export.comparison.id}.json").write_text(
            comparison_export.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
    report_path = out_dir / "report.md"
    report_path.write_text(
        render_markdown_report(
            run_exports=run_exports,
            comparison_export=comparison_export,
            agreement=agreement,
            source_note=source_note,
        ),
        encoding="utf-8",
    )
    return report_path


def main() -> int:
    """CLI entrypoint for DB-backed report generation."""
    parser = argparse.ArgumentParser(description="Build docs/results report from DB.")
    parser.add_argument("--run-id", action="append", required=True, help="Run UUID (repeatable).")
    parser.add_argument("--comparison-id", type=str, default=None, help="Optional Comparison UUID.")
    parser.add_argument(
        "--benchmark-version-id", type=str, default=None, help="Optional BenchmarkVersion UUID."
    )
    parser.add_argument("--out-dir", type=Path, default=Path("docs/results"))
    args = parser.parse_args()

    run_ids = tuple(UUID(rid) for rid in args.run_id)
    comp_id = UUID(args.comparison_id) if args.comparison_id else None
    bv_id = UUID(args.benchmark_version_id) if args.benchmark_version_id else None

    run_exports, comp_export, agreement = asyncio.run(
        fetch_report_data(
            run_ids=run_ids,
            comparison_id=comp_id,
            benchmark_version_id=bv_id,
        )
    )
    report_path = write_report_artifacts(
        run_exports=run_exports,
        comparison_export=comp_export,
        agreement=agreement,
        out_dir=args.out_dir,
    )
    sys.stdout.write(f"Generated {report_path}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
