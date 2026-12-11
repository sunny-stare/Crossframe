"""Validation tests for the chart-table-qa v1.0.0 benchmark dataset."""

from __future__ import annotations

from pathlib import Path

import yaml
from PIL import Image

from evalbench.schemas.benchmark import BenchmarkYaml, CaseDifficulty, CaseYaml

BENCHMARK_DIR = Path("benchmarks/chart-table-qa/1.0.0")
EXPECTED_CATEGORIES = frozenset(
    {
        "bar_chart_qa",
        "line_trend_qa",
        "table_extraction",
        "cross_modal_conflict",
        "safety_and_refusal",
    }
)


def test_chart_table_qa_manifest_and_cases_valid() -> None:
    manifest_raw = yaml.safe_load((BENCHMARK_DIR / "benchmark.yaml").read_text(encoding="utf-8"))
    manifest = BenchmarkYaml.model_validate(manifest_raw)
    assert manifest.slug == "chart-table-qa"
    assert manifest.version == "1.0.0"
    assert len(manifest.rubric) == 6

    case_files = sorted((BENCHMARK_DIR / "cases").glob("case_*.yaml"))
    assert len(case_files) >= 30

    seen_keys: set[str] = set()
    categories: set[str] = set()
    difficulties: set[CaseDifficulty] = set()

    for case_file in case_files:
        raw = yaml.safe_load(case_file.read_text(encoding="utf-8"))
        case = CaseYaml.model_validate(raw)
        assert case.case_key not in seen_keys
        seen_keys.add(case.case_key)
        categories.add(case.category)
        difficulties.add(case.difficulty)

        for asset in case.assets:
            asset_path = BENCHMARK_DIR / asset.path
            assert asset_path.is_file(), f"Missing asset: {asset_path}"
            with Image.open(asset_path) as img:
                assert img.width >= 800, f"Asset {asset_path} width {img.width} < 800px"
            assert asset.alt_description.strip()

    assert categories == EXPECTED_CATEGORIES
    assert difficulties == {CaseDifficulty.EASY, CaseDifficulty.MEDIUM, CaseDifficulty.HARD}
