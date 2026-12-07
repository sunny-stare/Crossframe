"""Pure pass-rate aggregation grouped by dimension and evaluator type."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True)
class PassRateBucket:
    """Pass rate aggregate for one (dimension_key, evaluator_type) slice."""

    dimension_key: str
    evaluator_type: str
    passed: int
    scored: int
    pass_rate: float


def compute_pass_rates(
    observations: Sequence[tuple[str, str, bool]],
) -> tuple[PassRateBucket, ...]:
    """Compute pass rates from (dimension_key, evaluator_type, passed) tuples."""
    counts: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for dimension_key, evaluator_type, passed in observations:
        bucket = counts[(dimension_key, evaluator_type)]
        bucket[1] += 1
        if passed:
            bucket[0] += 1

    return tuple(
        PassRateBucket(
            dimension_key=dim_key,
            evaluator_type=eval_type,
            passed=passed_cnt,
            scored=scored_cnt,
            pass_rate=round(passed_cnt / scored_cnt, 6),
        )
        for (dim_key, eval_type), (passed_cnt, scored_cnt) in sorted(counts.items())
    )
