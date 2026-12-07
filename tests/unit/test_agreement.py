"""Unit tests verifying Cohen's kappa and Krippendorff's alpha against reference fixtures."""

from __future__ import annotations

import json
from pathlib import Path

from evalbench.metrics.agreement import cohens_kappa_binary, krippendorffs_alpha_ordinal

_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "agreement_reference.json"


def test_agreement_metrics_match_reference_fixture() -> None:
    raw = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))

    kappa = cohens_kappa_binary(raw["binary_rater_a"], raw["binary_rater_b"])
    assert kappa == raw["expected_cohens_kappa"]

    alpha = krippendorffs_alpha_ordinal(raw["ordinal_reliability_matrix"])
    assert alpha == raw["expected_krippendorffs_alpha"]


def test_agreement_metrics_edge_cases() -> None:
    assert cohens_kappa_binary([True], [True]) is None
    assert cohens_kappa_binary([True, False], [True]) is None
    assert cohens_kappa_binary([True, True, True], [True, True, True]) == 1.0

    assert krippendorffs_alpha_ordinal([[1, 2]]) is None
    assert krippendorffs_alpha_ordinal([[1], [1]]) is None
    assert krippendorffs_alpha_ordinal([[3, 3, 3], [3, 3, 3]]) == 1.0
    assert krippendorffs_alpha_ordinal([[4, None, 2], [4, 1, None]]) is None
