"""Pure failure and status frequency counting."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


def compute_failure_frequency(
    statuses: Sequence[str], *, ok_status: str = "ok"
) -> tuple[dict[str, int], dict[str, int]]:
    """Return (all_status_counts, non_ok_failure_counts) sorted by key."""
    counts = Counter(statuses)
    all_counts = {key: counts[key] for key in sorted(counts)}
    failures = {key: counts[key] for key in sorted(counts) if key != ok_status}
    return all_counts, failures
