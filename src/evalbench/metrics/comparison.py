"""Pure paired comparison statistics and regression threshold evaluation."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

from scipy import stats  # type: ignore[import-untyped]  # scipy lacks py.typed stubs

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True)
class PairedObservation:
    """Single paired (baseline, candidate) score and pass observation for one dimension."""

    dimension_key: str
    baseline_score: int
    candidate_score: int
    baseline_passed: bool
    candidate_passed: bool


@dataclass(frozen=True)
class PairedDimensionStats:
    """Aggregate paired delta and significance statistics for one rubric dimension."""

    dimension_key: str
    paired_n: int
    baseline_mean: float
    candidate_mean: float
    mean_delta: float
    baseline_pass_rate: float
    candidate_pass_rate: float
    regressed_count: int
    improved_count: int
    unchanged_count: int
    mcnemar_p_value: float | None
    wilcoxon_p_value: float | None


@dataclass(frozen=True)
class DisagreementStats:
    """Human vs automated evaluator disagreement aggregate for one dimension."""

    dimension_key: str
    paired_n: int
    disagreement_count: int
    disagreement_rate: float
    mean_abs_score_delta: float


def mcnemar_p_value(
    baseline_passed: Sequence[bool],
    candidate_passed: Sequence[bool],
) -> float | None:
    """Compute exact two-sided McNemar p-value over paired binary pass/fail arrays.

    Returns None when sequences differ in length or are empty.
    Returns 1.0 when zero discordant pairs exist.
    """
    if len(baseline_passed) != len(candidate_passed) or not baseline_passed:
        return None
    pass_to_fail = sum(
        1 for b_ok, c_ok in zip(baseline_passed, candidate_passed, strict=True) if b_ok and not c_ok
    )
    fail_to_pass = sum(
        1 for b_ok, c_ok in zip(baseline_passed, candidate_passed, strict=True) if not b_ok and c_ok
    )
    discordant = pass_to_fail + fail_to_pass
    if discordant == 0:
        return 1.0
    result = stats.binomtest(
        min(pass_to_fail, fail_to_pass),
        discordant,
        0.5,
        alternative="two-sided",
    )
    pvalue = float(result.pvalue)
    if math.isnan(pvalue):
        return None
    return round(pvalue, 6)


def wilcoxon_p_value(
    baseline_scores: Sequence[int],
    candidate_scores: Sequence[int],
) -> float | None:
    """Compute two-sided Wilcoxon signed-rank p-value over paired ordinal scores.

    Returns None when fewer than 2 observations exist or all paired differences are zero.
    """
    if len(baseline_scores) != len(candidate_scores) or len(baseline_scores) < 2:  # noqa: PLR2004
        return None
    diffs = [c - b for b, c in zip(baseline_scores, candidate_scores, strict=True)]
    if all(diff == 0 for diff in diffs):
        return None
    res = stats.wilcoxon(candidate_scores, baseline_scores, zero_method="wilcox")
    pvalue = float(res.pvalue)
    if math.isnan(pvalue):
        return None
    return round(pvalue, 6)


def _summarize_dimension(
    dim_key: str,
    rows: Sequence[PairedObservation],
) -> PairedDimensionStats:
    n = len(rows)
    b_scores = [r.baseline_score for r in rows]
    c_scores = [r.candidate_score for r in rows]
    b_pass = [r.baseline_passed for r in rows]
    c_pass = [r.candidate_passed for r in rows]

    b_mean = sum(b_scores) / n
    c_mean = sum(c_scores) / n
    regressed = sum(1 for b, c in zip(b_scores, c_scores, strict=True) if c < b)
    improved = sum(1 for b, c in zip(b_scores, c_scores, strict=True) if c > b)
    unchanged = n - regressed - improved

    return PairedDimensionStats(
        dimension_key=dim_key,
        paired_n=n,
        baseline_mean=round(b_mean, 6),
        candidate_mean=round(c_mean, 6),
        mean_delta=round(c_mean - b_mean, 6),
        baseline_pass_rate=round(sum(1 for ok in b_pass if ok) / n, 6),
        candidate_pass_rate=round(sum(1 for ok in c_pass if ok) / n, 6),
        regressed_count=regressed,
        improved_count=improved,
        unchanged_count=unchanged,
        mcnemar_p_value=mcnemar_p_value(b_pass, c_pass),
        wilcoxon_p_value=wilcoxon_p_value(b_scores, c_scores),
    )


def compute_paired_dimension_stats(
    observations: Sequence[PairedObservation],
) -> tuple[PairedDimensionStats, ...]:
    """Group paired observations by dimension and compute deltas, rates, and p-values."""
    by_dim: dict[str, list[PairedObservation]] = defaultdict(list)
    for obs in observations:
        by_dim[obs.dimension_key].append(obs)
    return tuple(_summarize_dimension(dim_key, by_dim[dim_key]) for dim_key in sorted(by_dim))


def compute_evaluator_disagreement(
    pairs: Sequence[tuple[str, int, bool, int, bool]],
) -> tuple[DisagreementStats, ...]:
    """Compute human-vs-automated disagreement rate and mean |score delta| per dimension.

    Each input tuple is `(dimension_key, human_score, human_passed, auto_score, auto_passed)`.
    """
    by_dim: dict[str, list[tuple[int, bool, int, bool]]] = defaultdict(list)
    for dim_key, h_score, h_pass, a_score, a_pass in pairs:
        by_dim[dim_key].append((h_score, h_pass, a_score, a_pass))

    out: list[DisagreementStats] = []
    for dim_key in sorted(by_dim):
        rows = by_dim[dim_key]
        n = len(rows)
        disagree = sum(1 for _hs, h_pass, _as, a_pass in rows if h_pass != a_pass)
        abs_delta_sum = sum(abs(hs - aus) for hs, _hp, aus, _ap in rows)
        out.append(
            DisagreementStats(
                dimension_key=dim_key,
                paired_n=n,
                disagreement_count=disagree,
                disagreement_rate=round(disagree / n, 6),
                mean_abs_score_delta=round(abs_delta_sum / n, 6),
            )
        )
    return tuple(out)


def evaluate_regression_thresholds(
    dimension_rows: Sequence[tuple[str, int, float, float]],
    *,
    max_regressions: int | None = None,
    max_pass_rate_drop: float | None = None,
) -> tuple[bool, int, float, tuple[str, ...]]:
    """Evaluate regression gate thresholds over `(dimension, regressed_n, base_pr, cand_pr)`.

    Returns `(passed, regressed_total, max_pass_rate_drop_observed, breaches)`.
    """
    regressed_total = sum(regressed for _dim, regressed, _b_pr, _c_pr in dimension_rows)
    max_drop = 0.0
    breaches: list[str] = []

    for dim_key, _regressed, b_pr, c_pr in dimension_rows:
        drop = max(0.0, round(b_pr - c_pr, 6))
        max_drop = max(max_drop, drop)
        if max_pass_rate_drop is not None and drop > max_pass_rate_drop:
            breaches.append(
                f"Dimension '{dim_key}' pass rate dropped by {drop:.4f} "
                f"(limit {max_pass_rate_drop:.4f})."
            )

    if max_regressions is not None and regressed_total > max_regressions:
        breaches.append(
            f"Total regressed findings {regressed_total} exceeded limit {max_regressions}."
        )

    return len(breaches) == 0, regressed_total, round(max_drop, 6), tuple(breaches)
