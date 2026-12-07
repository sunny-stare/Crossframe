"""Pure cost summary metrics over USD Decimal values."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

_PRECISION = Decimal("0.00000001")


@dataclass(frozen=True)
class CostAggregate:
    """Aggregated cost metrics across executed cases."""

    total_cost_usd: Decimal
    cost_per_case_usd: Decimal | None
    cases_with_cost: int


def compute_cost_summary(costs: Sequence[Decimal | None]) -> CostAggregate:
    """Sum non-null USD costs and compute mean cost per metered case."""
    valid = [cost for cost in costs if cost is not None]
    if not valid:
        return CostAggregate(
            total_cost_usd=Decimal("0"),
            cost_per_case_usd=None,
            cases_with_cost=0,
        )
    total = sum(valid, start=Decimal("0")).quantize(_PRECISION)
    per_case = (total / Decimal(len(valid))).quantize(_PRECISION)
    return CostAggregate(
        total_cost_usd=total,
        cost_per_case_usd=per_case,
        cases_with_cost=len(valid),
    )
