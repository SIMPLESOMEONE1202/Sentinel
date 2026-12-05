"""Gate-side projected portfolio arithmetic, kept separate from agent code."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from sentinel.compliance.types import GateContext, TradeProposal, rating_rank, valid_side
from sentinel.models import AssetClass, Rating, Side
from sentinel.execution_costs import execution_terms

RATIO_PLACES = Decimal("0.00000001")


@dataclass(frozen=True)
class ProjectedPortfolio:
    client_id: str
    quantities: dict[str, int]
    values_paise: dict[str, int]
    cash_paise: int
    nav_paise: int
    allocation_paise: dict[str, int]
    allocation_weights: dict[str, Decimal]
    issuer_values_paise: dict[str, int]
    issuer_weights: dict[str, Decimal]
    instrument_weights: dict[str, Decimal]
    sector_values_paise: dict[str, int]
    sector_weights: dict[str, Decimal]
    duration_years: Decimal
    liquidatable_cash_paise: int
    liquidatable_holdings_paise: int
    liquidatable_five_day_paise: int
    liquidatable_ratio: Decimal
    fee_paise: int = 0
    trade_cost_paise: int = 0


@dataclass(frozen=True)
class Violation:
    rule_id: str
    scope_id: str
    observed: Decimal
    limit: Decimal
    severity: Decimal


def ratio(value_paise: int, nav_paise: int) -> Decimal:
    if nav_paise < 0:
        raise ValueError("portfolio NAV cannot be negative")
    if nav_paise == 0:
        if value_paise == 0:
            return Decimal("0").quantize(RATIO_PLACES)
        raise ValueError("portfolio NAV must be positive for ratio calculations")
    return (Decimal(value_paise) / Decimal(nav_paise)).quantize(RATIO_PLACES, rounding=ROUND_CEILING)


def _rounded_fee(notional_paise: int, rate: Decimal) -> int:
    return int((Decimal(notional_paise) * rate).to_integral_value(rounding=ROUND_CEILING))


def project_portfolio(
    context: GateContext,
    proposal: TradeProposal | None = None,
    *,
    client_id: str | None = None,
) -> ProjectedPortfolio:
    """Mark current holdings and, if supplied, project one proposed trade including costs."""
    target_client_id = proposal.client_id if proposal is not None else client_id
    if target_client_id is None:
        raise ValueError("client_id is required to calculate a portfolio")
    client = context.client(target_client_id)
    portfolio = context.portfolio(target_client_id)
    if client is None or portfolio is None:
        raise ValueError("proposal references an unknown client or portfolio")
    quantities = {holding.instrument_id: holding.quantity for holding in portfolio.holdings}
    cash = portfolio.cash.amount_paise
    fee_paise = 0
    trade_cost_paise = 0

    if proposal is not None:
        instrument = context.instrument(proposal.instrument_id)
        if instrument is None:
            raise ValueError("proposal references an unknown instrument")
        market_mark = context.market.instruments.get(proposal.instrument_id)
        if market_mark is None:
            raise ValueError("instrument has no current market mark")
        side = valid_side(proposal)
        if side is None:
            raise ValueError("proposal side is not BUY or SELL")
        if proposal.quantity <= 0 or proposal.proposed_price_paise <= 0:
            raise ValueError("proposal quantity and price must be positive")

        old_quantity = quantities.get(proposal.instrument_id, 0)
        if side == Side.SELL and proposal.quantity > old_quantity:
            raise ValueError("sell quantity exceeds current holdings")
        quantities[proposal.instrument_id] = old_quantity + proposal.quantity if side == Side.BUY else old_quantity - proposal.quantity

        execution_mark = market_mark.price_paise
        execution_price, gross, fee_paise, cash_delta, _ = execution_terms(
            execution_mark, proposal.quantity, market_mark.daily_capacity_paise,
            instrument.spread_rate, instrument.fee_rate, side,
        )
        trade_cost_paise = gross
        cash += cash_delta

    values: dict[str, int] = {}
    for instrument_id, quantity in quantities.items():
        if quantity < 0:
            raise ValueError("projected holdings cannot be negative")
        if quantity == 0:
            continue
        mark = context.market.instruments.get(instrument_id)
        if mark is None:
            raise ValueError(f"holding {instrument_id} has no current market mark")
        values[instrument_id] = quantity * mark.price_paise

    nav = cash + sum(values.values())
    if nav < 0:
        raise ValueError("projected NAV cannot be negative")

    allocation = {"equity": 0, "debt": 0, "gold": 0, "cash_liquid": cash}
    issuer_values: dict[str, int] = {}
    sector_values: dict[str, int] = {}
    for instrument_id, value in values.items():
        held_instrument = context.instruments[instrument_id]
        if held_instrument.asset_class == AssetClass.EQUITY:
            allocation["equity"] += value
        elif held_instrument.asset_class in (AssetClass.DEBT, AssetClass.DIVERSIFIED_DEBT):
            allocation["debt"] += value
        elif held_instrument.asset_class == AssetClass.GOLD:
            allocation["gold"] += value
        else:
            allocation["cash_liquid"] += value
        issuer_values[held_instrument.issuer] = issuer_values.get(held_instrument.issuer, 0) + value
        if held_instrument.asset_class == AssetClass.EQUITY and not held_instrument.diversified and held_instrument.sector:
            sector_values[held_instrument.sector] = sector_values.get(held_instrument.sector, 0) + value

    debt_value = 0
    duration_value = Decimal(0)
    for instrument_id, value in values.items():
        held_instrument = context.instruments[instrument_id]
        if held_instrument.asset_class not in (AssetClass.DEBT, AssetClass.DIVERSIFIED_DEBT):
            continue
        debt_value += value
        duration_value += Decimal(value) * (held_instrument.duration_years or Decimal(0))
    duration = duration_value / Decimal(debt_value) if debt_value else Decimal(0)

    available_cash = max(
        cash
        - context.policy.global_policy.liquidity_reserve_paise
        - context.withdrawals_due_paise.get(target_client_id, 0),
        0,
    )
    liquidatable_holdings = 0
    participation = context.policy.global_policy.daily_capacity_participation
    liquidity_multiplier = context.market.conditions.liquidity_multiplier
    for instrument_id, quantity in quantities.items():
        if quantity <= 0:
            continue
        held_instrument = context.instruments[instrument_id]
        price = context.market.instruments[instrument_id].price_paise
        five_day_capacity = (
            Decimal(5)
            * Decimal(held_instrument.daily_capacity_paise)
            * liquidity_multiplier
            * participation
        )
        sellable_lots = (five_day_capacity / Decimal(price * held_instrument.lot_size)).to_integral_value(rounding=ROUND_FLOOR)
        sellable_units = min(quantity, int(sellable_lots) * held_instrument.lot_size)
        value_after_haircut = (
            Decimal(sellable_units * price)
            * (Decimal(1) - held_instrument.liquidity_haircut_pct)
        )
        liquidatable_holdings += int(value_after_haircut.to_integral_value(rounding=ROUND_FLOOR))
    liquidatable = min(nav, available_cash + liquidatable_holdings)

    issuer_weights = {key: ratio(value, nav) for key, value in issuer_values.items()}
    instrument_weights = {key: ratio(value, nav) for key, value in values.items()}
    sector_weights = {key: ratio(value, nav) for key, value in sector_values.items()}
    return ProjectedPortfolio(
        client_id=target_client_id,
        quantities=quantities,
        values_paise=values,
        cash_paise=cash,
        nav_paise=nav,
        allocation_paise=allocation,
        allocation_weights={key: ratio(value, nav) for key, value in allocation.items()},
        issuer_values_paise=issuer_values,
        issuer_weights=issuer_weights,
        instrument_weights=instrument_weights,
        sector_values_paise=sector_values,
        sector_weights=sector_weights,
        duration_years=duration,
        liquidatable_cash_paise=available_cash,
        liquidatable_holdings_paise=liquidatable_holdings,
        liquidatable_five_day_paise=liquidatable,
        liquidatable_ratio=ratio(liquidatable, nav),
        fee_paise=fee_paise,
        trade_cost_paise=trade_cost_paise,
    )


def portfolio_violations(context: GateContext, state: ProjectedPortfolio) -> dict[tuple[str, str], Violation]:
    """Return hard state violations for portfolio rules 07-12, keyed by rule/scope."""
    client = context.client(state.client_id)
    if client is None:
        raise ValueError("portfolio state references unknown client")
    profile = context.policy.profiles[client.profile]
    violations: dict[tuple[str, str], Violation] = {}

    for name in ("equity", "debt", "gold", "cash_liquid"):
        band = getattr(profile, name)
        observed = state.allocation_weights[name]
        if observed < band.lower:
            violations[("RULE-07", name)] = Violation("RULE-07", name, observed, band.lower, band.lower - observed)
        elif observed > band.upper:
            violations[("RULE-07", name)] = Violation("RULE-07", name, observed, band.upper, observed - band.upper)

    issuer_values: dict[str, int] = {}
    for instrument_id, value in state.values_paise.items():
        instrument = context.instruments[instrument_id]
        rating = context.market.ratings.get(instrument_id, instrument.rating)
        if rating == Rating.SOVEREIGN or instrument.diversified:
            continue
        issuer_values[instrument.issuer] = issuer_values.get(instrument.issuer, 0) + value
    for issuer, value in issuer_values.items():
        observed = ratio(value, state.nav_paise)
        if observed > profile.issuer_cap:
            violations[("RULE-08", issuer)] = Violation("RULE-08", issuer, observed, profile.issuer_cap, observed - profile.issuer_cap)

    for instrument_id, value in state.values_paise.items():
        instrument = context.instruments[instrument_id]
        rating = context.market.ratings.get(instrument_id, instrument.rating)
        if rating == Rating.SOVEREIGN or instrument.diversified:
            continue
        observed = ratio(value, state.nav_paise)
        if observed > profile.instrument_cap:
            violations[("RULE-09", instrument_id)] = Violation("RULE-09", instrument_id, observed, profile.instrument_cap, observed - profile.instrument_cap)

    for sector, value in state.sector_values_paise.items():
        observed = ratio(value, state.nav_paise)
        if observed > profile.sector_cap:
            violations[("RULE-10", sector)] = Violation("RULE-10", sector, observed, profile.sector_cap, observed - profile.sector_cap)

    if state.duration_years > profile.maximum_modified_duration_years:
        violations[("RULE-11", "portfolio")] = Violation(
            "RULE-11", "portfolio", state.duration_years, profile.maximum_modified_duration_years,
            state.duration_years - profile.maximum_modified_duration_years,
        )

    if state.liquidatable_ratio < profile.minimum_five_day_liquidatable:
        violations[("RULE-12", "portfolio")] = Violation(
            "RULE-12", "portfolio", state.liquidatable_ratio, profile.minimum_five_day_liquidatable,
            profile.minimum_five_day_liquidatable - state.liquidatable_ratio,
        )
    return violations
