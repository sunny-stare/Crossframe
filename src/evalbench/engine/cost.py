"""Deterministic token cost calculation in USD."""

from __future__ import annotations

from decimal import Decimal

_ONE_MILLION = Decimal("1000000")
_PRECISION = Decimal("0.00000001")


def compute_cost_usd(
    *,
    input_tokens: int | None,
    output_tokens: int | None,
    price_input_per_mtok: Decimal,
    price_output_per_mtok: Decimal,
) -> Decimal | None:
    """Compute exact inference cost in USD from token counts and per-1M-token rates.

    Returns None if token counts are unavailable from the provider.
    """
    if input_tokens is None and output_tokens is None:
        return None
    in_tok = Decimal(max(0, input_tokens or 0))
    out_tok = Decimal(max(0, output_tokens or 0))
    total = ((in_tok * price_input_per_mtok) + (out_tok * price_output_per_mtok)) / _ONE_MILLION
    return total.quantize(_PRECISION)
