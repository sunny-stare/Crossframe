"""Business logic for streaming JSON and CSV exports of runs and comparisons."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from typing import TYPE_CHECKING, Protocol

from evalbench.metrics.cost_summary import compute_cost_summary
from evalbench.metrics.pass_rate import compute_pass_rates
from evalbench.metrics.percentile import compute_percentile
from evalbench.schemas.export import (
    ComparisonExportPayload,
    ExportBenchmarkInfo,
    ExportComparisonHeader,
    ExportDimensionPassSummary,
    ExportLatencySummary,
    ExportModelInfo,
    ExportResultRow,
    ExportRunHeader,
    ExportRunSummary,
    RunExportPayload,
)
from evalbench.schemas.run import RunResultStatus

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from uuid import UUID

    from evalbench.repositories.export_repo import RunExportContext
    from evalbench.schemas.comparison import ComparisonDTO, ComparisonFindingDTO


class ExportRepositoryProtocol(Protocol):
    """Persistence port required by ExportService."""

    async def load_run_export_context(self, run_id: UUID) -> RunExportContext:
        """Load full run export context."""

    async def load_comparison_export_context(
        self, comparison_id: UUID
    ) -> tuple[ComparisonDTO, tuple[ComparisonFindingDTO, ...]]:
        """Load comparison and all findings."""


def _csv_row(values: list[object]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(values)
    return buf.getvalue()


def _build_pass_rate_by_dimension(
    ctx: RunExportContext,
) -> dict[str, ExportDimensionPassSummary]:
    observations = [
        (score.dimension_key, score.evaluator_type, score.passed)
        for rec in ctx.results
        for score in rec.scores
    ]
    buckets = compute_pass_rates(observations)
    rates: dict[str, dict[str, float]] = defaultdict(dict)
    scored_results_by_dim: dict[str, set[UUID]] = defaultdict(set)

    for rec in ctx.results:
        for score in rec.scores:
            scored_results_by_dim[score.dimension_key].add(rec.run_result_id)
    for bucket in buckets:
        rates[bucket.dimension_key][bucket.evaluator_type] = bucket.pass_rate

    return {
        dim_key: ExportDimensionPassSummary(
            rule=rates[dim_key].get("rule"),
            llm_judge=rates[dim_key].get("llm_judge"),
            human=rates[dim_key].get("human"),
            n=len(scored_results_by_dim[dim_key]),
        )
        for dim_key in sorted(rates)
    }


def _build_run_header(ctx: RunExportContext) -> ExportRunHeader:
    return ExportRunHeader(
        id=ctx.run.id,
        model=ExportModelInfo(
            provider=ctx.model.provider,
            model_id=ctx.model.model_id,
            params=ctx.model.params,
        ),
        benchmark=ExportBenchmarkInfo(
            slug=ctx.benchmark_slug,
            version=ctx.benchmark_version,
            content_hash=ctx.content_hash,
        ),
        git_sha=ctx.run.git_sha,
        started_at=ctx.run.started_at,
        finished_at=ctx.run.finished_at,
    )


def _build_run_summary(ctx: RunExportContext) -> ExportRunSummary:
    ok_latencies = [
        rec.latency_ms
        for rec in ctx.results
        if rec.status == RunResultStatus.OK and rec.latency_ms is not None
    ]
    errors = sum(1 for rec in ctx.results if rec.status != RunResultStatus.OK)
    cost = compute_cost_summary([rec.cost_usd for rec in ctx.results])
    return ExportRunSummary(
        cases=len(ctx.results),
        errors=errors,
        latency_ms=ExportLatencySummary(
            p50=compute_percentile(ok_latencies, 50.0),
            p95=compute_percentile(ok_latencies, 95.0),
        ),
        cost_usd=cost.total_cost_usd,
        pass_rate_by_dimension=_build_pass_rate_by_dimension(ctx),
    )


class ExportService:
    """Builds schema-compliant JSON and CSV exports for runs and comparisons."""

    def __init__(self, repo: ExportRepositoryProtocol) -> None:
        self._repo = repo

    async def build_run_export(self, run_id: UUID) -> RunExportPayload:
        """Build structured RunExportPayload matching ARCHITECTURE §6.1."""
        ctx = await self._repo.load_run_export_context(run_id)
        rows = tuple(
            ExportResultRow(
                case_key=rec.case_key,
                status=rec.status.value,
                prompt=rec.prompt_text,
                response=rec.response_text,
                scores=rec.scores,
                reviews=rec.reviews,
            )
            for rec in ctx.results
        )
        return RunExportPayload(
            run=_build_run_header(ctx),
            summary=_build_run_summary(ctx),
            results=rows,
        )

    def iter_run_export_json(self, payload: RunExportPayload) -> AsyncIterator[bytes]:
        """Return async byte iterator for a pre-built RunExportPayload."""

        async def _gen() -> AsyncIterator[bytes]:
            yield payload.model_dump_json(indent=2).encode("utf-8")

        return _gen()

    def iter_run_export_csv(self, payload: RunExportPayload) -> AsyncIterator[str]:
        """Return async CSV line iterator (one row per case x dimension x evaluator)."""

        async def _gen() -> AsyncIterator[str]:
            yield _csv_row(
                [
                    "case_key",
                    "status",
                    "dimension_key",
                    "evaluator_type",
                    "evaluator_id",
                    "score",
                    "passed",
                    "rationale",
                ]
            )
            for row in payload.results:
                for score in row.scores:
                    yield _csv_row(
                        [
                            row.case_key,
                            row.status,
                            score.dimension_key,
                            score.evaluator_type,
                            score.evaluator_id,
                            score.score,
                            score.passed,
                            score.rationale or "",
                        ]
                    )

        return _gen()

    async def build_comparison_export(self, comparison_id: UUID) -> ComparisonExportPayload:
        """Build structured ComparisonExportPayload."""
        comp, findings = await self._repo.load_comparison_export_context(comparison_id)
        return ComparisonExportPayload(
            comparison=ExportComparisonHeader(
                id=comp.id,
                baseline_run_id=comp.baseline_run_id,
                candidate_run_id=comp.candidate_run_id,
                created_at=comp.created_at,
            ),
            summary=comp.summary,
            findings=findings,
        )

    def iter_comparison_export_json(self, payload: ComparisonExportPayload) -> AsyncIterator[bytes]:
        """Return async byte iterator for a pre-built ComparisonExportPayload."""

        async def _gen() -> AsyncIterator[bytes]:
            yield payload.model_dump_json(indent=2).encode("utf-8")

        return _gen()

    def iter_comparison_export_csv(self, payload: ComparisonExportPayload) -> AsyncIterator[str]:
        """Return async CSV line iterator (one row per paired finding)."""

        async def _gen() -> AsyncIterator[str]:
            yield _csv_row(
                [
                    "case_key",
                    "test_case_id",
                    "dimension_key",
                    "baseline_score",
                    "candidate_score",
                    "delta",
                    "kind",
                    "evaluator_basis",
                ]
            )
            for finding in payload.findings:
                yield _csv_row(
                    [
                        finding.case_key,
                        str(finding.test_case_id),
                        finding.dimension_key,
                        finding.baseline_score,
                        finding.candidate_score,
                        finding.delta,
                        finding.kind.value,
                        finding.evaluator_basis.value,
                    ]
                )

        return _gen()
