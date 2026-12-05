"""Deterministic spread, impact, execution-price, and fee arithmetic."""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from sentinel.models import Side


def execution_terms(reference_price_paise: int, quantity: int, daily_capacity_paise: int,
                    spread_rate: Decimal, fee_rate: Decimal, side: Side) -> tuple[int, int, int, int, Decimal]:
    """Return (price, gross, fee, cash_delta, impact_rate) using only integer paise at edges."""
    reference_notional = reference_price_paise * quantity
    impact_rate = min(Decimal("0.01"), Decimal(reference_notional) / Decimal(max(1, daily_capacity_paise)) * Decimal("0.01"))
    total_cost_rate = spread_rate + impact_rate
    if side == Side.BUY:
        price = int((Decimal(reference_price_paise) * (Decimal(1) + total_cost_rate)).to_integral_value(rounding=ROUND_CEILING))
        gross = price * quantity
        fee = int((Decimal(gross) * fee_rate).to_integral_value(rounding=ROUND_CEILING))
        delta = -(gross + fee)
    else:
        price = int((Decimal(reference_price_paise) * (Decimal(1) - total_cost_rate)).to_integral_value(rounding=ROUND_FLOOR))
        gross = price * quantity
        fee = int((Decimal(gross) * fee_rate).to_integral_value(rounding=ROUND_CEILING))
        delta = gross - fee
    return price, gross, fee, delta, impact_rate
