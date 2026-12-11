"""Tests for evidence generation script and docs/results/ report artifacts."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from scripts.generate_evidence import generate_evidence


def test_generate_evidence_creates_valid_artifacts(tmp_path: Path) -> None:
    report_path = asyncio.run(
        generate_evidence(
            benchmark_dir=Path("benchmarks/chart-table-qa/1.0.0"),
            out_dir=tmp_path,
        )
    )
    assert report_path.is_file()
    report_text = report_path.read_text(encoding="utf-8")
    assert "chart-table-qa@1.0.0" in report_text
    assert "Inter-Rater Agreement" in report_text
    assert "Paired Comparison" in report_text

    run_files = sorted(tmp_path.glob("run_*.json"))
    comp_files = sorted(tmp_path.glob("comparison_*.json"))
    assert len(run_files) == 2
    assert len(comp_files) == 1

    for rf in run_files:
        data = json.loads(rf.read_text(encoding="utf-8"))
        assert data["summary"]["cases"] == 35
        assert len(data["results"]) == 35

    comp_data = json.loads(comp_files[0].read_text(encoding="utf-8"))
    assert comp_data["summary"]["paired_cases"] == 35
    assert len(comp_data["findings"]) > 0


def test_committed_docs_results_exist() -> None:
    results_dir = Path("docs/results")
    assert (results_dir / "report.md").is_file()
    assert len(list(results_dir.glob("run_*.json"))) == 2
    assert len(list(results_dir.glob("comparison_*.json"))) == 1
