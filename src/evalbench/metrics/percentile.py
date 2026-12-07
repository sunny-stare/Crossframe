"""Pure linear-interpolation percentile computation."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


def compute_percentile(values: Sequence[int | float], q: float) -> float | None:
    """Compute the q-th percentile (0 <= q <= 100) using linear interpolation.

    Matches PostgreSQL `percentile_cont(q / 100.0)` and `numpy.percentile(..., method="linear")`.
    """
    if not (0.0 <= q <= 100.0):  # noqa: PLR2004
        msg = f"Percentile q must lie in [0, 100], got {q}"
        raise ValueError(msg)
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (q / 100.0) * (len(ordered) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return ordered[lo]
    weight = rank - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * weight, 6)
