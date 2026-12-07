"""Unit tests verifying pure metrics against committed hand-verified reference fixtures."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from evalbench.metrics.cost_summary import compute_cost_summary
from evalbench.metrics.failure_frequency import compute_failure_frequency
from evalbench.metrics.pass_rate import compute_pass_rates
from evalbench.metrics.percentile import compute_percentile

_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "metrics_reference.json"


def test_metrics_match_reference_fixture() -> None:
    raw = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))

    p50 = compute_percentile(raw["latencies_ms"], 50.0)
    p95 = compute_percentile(raw["latencies_ms"], 95.0)
    assert p50 == raw["expected_p50_ms"]
    assert p95 == raw["expected_p95_ms"]

    observations = [tuple(item) for item in raw["observations"]]
    buckets = compute_pass_rates(observations)
    got_rates = [
        {
            "dimension_key": b.dimension_key,
            "evaluator_type": b.evaluator_type,
            "passed": b.passed,
            "scored": b.scored,
            "pass_rate": b.pass_rate,
        }
        for b in buckets
    ]
    assert got_rates == raw["expected_pass_rates"]

    costs = [Decimal(c) if c is not None else None for c in raw["costs_usd"]]
    cost_agg = compute_cost_summary(costs)
    assert cost_agg.total_cost_usd == Decimal(raw["expected_total_cost_usd"])
    assert cost_agg.cost_per_case_usd == Decimal(raw["expected_cost_per_case_usd"])
    assert cost_agg.cases_with_cost == raw["expected_cases_with_cost"]

    status_counts, failures = compute_failure_frequency(raw["statuses"])
    assert status_counts == raw["expected_status_counts"]
    assert failures == raw["expected_failures"]


def test_metrics_edge_cases() -> None:
    assert compute_percentile([], 50.0) is None
    assert compute_percentile([42], 95.0) == 42.0
    assert compute_percentile([10, 20, 30], 0.0) == 10.0
    assert compute_percentile([10, 20, 30], 100.0) == 30.0
    with pytest.raises(ValueError, match="Percentile q"):
        compute_percentile([1, 2], 101.0)

    empty_cost = compute_cost_summary([None, None])
    assert empty_cost.total_cost_usd == Decimal("0")
    assert empty_cost.cost_per_case_usd is None
    assert empty_cost.cases_with_cost == 0

    assert compute_pass_rates([]) == ()
