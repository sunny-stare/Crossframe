"""Unit tests for Phase C reproducibility and report scripts."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
import yaml
from scripts.build_report import render_markdown_report
from scripts.run_benchmark import load_run_config

from evalbench.errors import ValidationDomainError
from evalbench.schemas.comparison import (
    ComparisonSummaryPayload,
    DimensionComparisonSummary,
    EvaluatorBasis,
    TagClusterDTO,
)
from evalbench.schemas.export import (
    ComparisonExportPayload,
    ExportBenchmarkInfo,
    ExportComparisonHeader,
    ExportDimensionPassSummary,
    ExportLatencySummary,
    ExportModelInfo,
    ExportRunHeader,
    ExportRunSummary,
    RunExportPayload,
)
from evalbench.schemas.run import ModelParams

if TYPE_CHECKING:
    from pathlib import Path


def test_load_run_config_valid_and_invalid(tmp_path: Path) -> None:
    good = tmp_path / "good.yaml"
    good.write_text(
        yaml.safe_dump(
            {
                "benchmark_path": "demo/0.1.0",
                "model": {
                    "name": "fake",
                    "provider": "fake",
                    "model_id": "fake-1",
                },
            }
        ),
        encoding="utf-8",
    )
    cfg = load_run_config(good)
    assert cfg.benchmark_path == "demo/0.1.0"

    bad = tmp_path / "bad.yaml"
    bad.write_text("not: valid: [", encoding="utf-8")
    with pytest.raises(ValidationDomainError):
        load_run_config(bad)


def test_render_markdown_report_contains_run_and_comparison_ids() -> None:
    now = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
    run_id = uuid4()
    comp_id = uuid4()
    run_exp = RunExportPayload(
        run=ExportRunHeader(
            id=run_id,
            model=ExportModelInfo(provider="fake", model_id="fake-1", params=ModelParams()),
            benchmark=ExportBenchmarkInfo(slug="demo", version="0.1.0", content_hash="abc"),
            git_sha="deadbeef",
            started_at=now,
            finished_at=now,
        ),
        summary=ExportRunSummary(
            cases=10,
            errors=1,
            latency_ms=ExportLatencySummary(p50=120.0, p95=240.0),
            cost_usd=Decimal("0.0150"),
            pass_rate_by_dimension={
                "task_correctness": ExportDimensionPassSummary(rule=0.9, human=0.8, n=10)
            },
        ),
        results=(),
    )
    comp_exp = ComparisonExportPayload(
        comparison=ExportComparisonHeader(
            id=comp_id,
            baseline_run_id=run_id,
            candidate_run_id=uuid4(),
            created_at=now,
        ),
        summary=ComparisonSummaryPayload(
            paired_cases=10,
            evaluator_basis=EvaluatorBasis.RULE,
            dimensions=(
                DimensionComparisonSummary(
                    dimension_key="task_correctness",
                    evaluator_basis=EvaluatorBasis.RULE,
                    paired_n=10,
                    baseline_mean=3.5,
                    candidate_mean=3.0,
                    mean_delta=-0.5,
                    baseline_pass_rate=0.9,
                    candidate_pass_rate=0.7,
                    regressed_count=2,
                    improved_count=0,
                    unchanged_count=8,
                    mcnemar_p_value=0.5,
                    wilcoxon_p_value=0.25,
                ),
            ),
            tag_clusters=(TagClusterDTO(tag_key="ocr_misread", count=2),),
        ),
        findings=(),
    )
    md = render_markdown_report(run_exports=(run_exp,), comparison_export=comp_exp)
    assert str(run_id) in md
    assert str(comp_id) in md
    assert "ocr_misread" in md
    assert "0.9000" in md
