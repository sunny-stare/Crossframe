"""Pure inter-rater agreement metrics (Cohen's kappa binary, Krippendorff's alpha ordinal)."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import krippendorff
import numpy as np
from sklearn.metrics import cohen_kappa_score  # type: ignore[import-untyped]  # no stubs

if TYPE_CHECKING:
    from collections.abc import Sequence


def cohens_kappa_binary(
    rater_a: Sequence[bool],
    rater_b: Sequence[bool],
) -> float | None:
    """Compute Cohen's kappa over paired binary pass/fail decisions.

    Returns None when fewer than 2 paired items exist or lengths differ.
    Returns 1.0 when both raters agree on every item with zero label variance.
    """
    if len(rater_a) != len(rater_b) or len(rater_a) < 2:  # noqa: PLR2004
        return None
    a_ints = [1 if val else 0 for val in rater_a]
    b_ints = [1 if val else 0 for val in rater_b]
    if len(set(a_ints)) == 1 and a_ints == b_ints:
        return 1.0
    score = float(cohen_kappa_score(a_ints, b_ints))
    if math.isnan(score):
        return None
    return round(score, 6)


def krippendorffs_alpha_ordinal(
    reliability_matrix: Sequence[Sequence[int | None]],
) -> float | None:
    """Compute Krippendorff's alpha (ordinal level) across >=2 raters and >=2 items.

    Rows represent raters; columns represent items (None marks unrated entries).
    Returns None if fewer than 2 raters or fewer than 2 doubly-rated items exist.
    """
    if len(reliability_matrix) < 2:  # noqa: PLR2004
        return None
    n_items = len(reliability_matrix[0]) if reliability_matrix else 0
    if n_items < 2 or any(len(row) != n_items for row in reliability_matrix):  # noqa: PLR2004
        return None

    doubly_rated_cols = sum(
        1
        for col in range(n_items)
        if sum(1 for row in reliability_matrix if row[col] is not None) >= 2  # noqa: PLR2004
    )
    if doubly_rated_cols < 2:  # noqa: PLR2004
        return None

    arr = np.array(
        [[np.nan if val is None else float(val) for val in row] for row in reliability_matrix],
        dtype=float,
    )
    distinct = {float(v) for row in reliability_matrix for v in row if v is not None}
    if len(distinct) <= 1:
        return 1.0 if distinct else None
    alpha_val = float(krippendorff.alpha(reliability_data=arr, level_of_measurement="ordinal"))
    if math.isnan(alpha_val):
        return None
    return round(alpha_val, 6)
