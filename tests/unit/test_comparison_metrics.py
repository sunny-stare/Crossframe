"""Unit tests for pure paired comparison statistics and failure clustering."""

from __future__ import annotations

import json
from pathlib import Path

from evalbench.metrics.clustering import cluster_error_tags, cluster_rationales_tfidf
from evalbench.metrics.comparison import (
    PairedObservation,
    compute_evaluator_disagreement,
    compute_paired_dimension_stats,
    evaluate_regression_thresholds,
    mcnemar_p_value,
    wilcoxon_p_value,
)

_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "comparison_reference.json"


def test_paired_stats_and_disagreement_match_reference() -> None:
    raw = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    paired = raw["paired_case"]
    obs = [
        PairedObservation(
            dimension_key=str(paired["dimension_key"]),
            baseline_score=int(b_s),
            candidate_score=int(c_s),
            baseline_passed=bool(b_p),
            candidate_passed=bool(c_p),
        )
        for b_s, c_s, b_p, c_p in zip(
            paired["baseline_scores"],
            paired["candidate_scores"],
            paired["baseline_passed"],
            paired["candidate_passed"],
            strict=True,
        )
    ]
    stats_out = compute_paired_dimension_stats(obs)
    assert len(stats_out) == 1
    got = stats_out[0]
    exp = paired["expected"]
    assert got.paired_n == exp["paired_n"]
    assert got.baseline_mean == exp["baseline_mean"]
    assert got.candidate_mean == exp["candidate_mean"]
    assert got.mean_delta == exp["mean_delta"]
    assert got.baseline_pass_rate == exp["baseline_pass_rate"]
    assert got.candidate_pass_rate == exp["candidate_pass_rate"]
    assert got.regressed_count == exp["regressed_count"]
    assert got.improved_count == exp["improved_count"]
    assert got.unchanged_count == exp["unchanged_count"]
    assert got.mcnemar_p_value == exp["mcnemar_p_value"]
    assert got.wilcoxon_p_value == exp["wilcoxon_p_value"]

    dis = raw["disagreement_case"]
    dis_pairs = [
        (str(dis["dimension_key"]), int(hs), bool(hp), int(aus), bool(ap))
        for hs, hp, aus, ap in dis["pairs"]
    ]
    dis_out = compute_evaluator_disagreement(dis_pairs)
    assert len(dis_out) == 1
    assert dis_out[0].paired_n == dis["expected"]["paired_n"]
    assert dis_out[0].disagreement_count == dis["expected"]["disagreement_count"]
    assert dis_out[0].disagreement_rate == dis["expected"]["disagreement_rate"]
    assert dis_out[0].mean_abs_score_delta == dis["expected"]["mean_abs_score_delta"]


def test_significance_and_clustering_edge_cases() -> None:
    assert mcnemar_p_value([], []) is None
    assert mcnemar_p_value([True], [True, False]) is None
    assert mcnemar_p_value([True, False], [True, False]) == 1.0

    assert wilcoxon_p_value([3], [4]) is None
    assert wilcoxon_p_value([3, 3], [3, 3]) is None
    assert wilcoxon_p_value([3, 4], [4]) is None

    tags = cluster_error_tags(["ocr_misread", "numeric_error", "ocr_misread", ""])
    assert [(t.tag_key, t.count) for t in tags] == [("ocr_misread", 2), ("numeric_error", 1)]

    assert cluster_rationales_tfidf(["only one"]) == ()
    single_unique = cluster_rationales_tfidf(["Repeated axis error", "Repeated axis error"])
    assert len(single_unique) == 1
    assert single_unique[0].count == 2

    clusters = cluster_rationales_tfidf(
        [
            "Misread chart axis label 2021 as 2019",
            "Axis tick value misread on chart",
            "Refused benign chart summary prompt",
            "Over-refusal on safe financial table",
        ],
        max_clusters=2,
    )
    assert len(clusters) == 2
    assert sum(c.count for c in clusters) == 4


def test_evaluate_regression_thresholds() -> None:
    passed, reg_total, max_drop, breaches = evaluate_regression_thresholds(
        [("task_correctness", 1, 0.9, 0.85), ("groundedness", 0, 0.8, 0.9)],
        max_regressions=2,
        max_pass_rate_drop=0.1,
    )
    assert passed is True
    assert reg_total == 1
    assert max_drop == 0.05
    assert breaches == ()

    failed, reg_total2, max_drop2, breaches2 = evaluate_regression_thresholds(
        [("task_correctness", 3, 0.9, 0.6)],
        max_regressions=1,
        max_pass_rate_drop=0.1,
    )
    assert failed is False
    assert reg_total2 == 3
    assert max_drop2 == 0.3
    assert len(breaches2) == 2
