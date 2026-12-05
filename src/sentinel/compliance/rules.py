"""Fifteen independently callable deterministic Compliance Gate checks."""

from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR
from typing import Callable

from sentinel.compliance.calculations import portfolio_violations, project_portfolio
from sentinel.compliance.types import GateContext, RuleResult, RuleStatus, TradeProposal, rating_rank, valid_side
from sentinel.models import AssetClass, Rating, Side


def _result(rule_id: str, status: RuleStatus, observed: object, limit: object, explanation: str) -> RuleResult:
    return RuleResult(
        rule_id=rule_id,
        status=status,
        observed_value=str(observed),
        limit=str(limit),
        explanation=explanation,
    )


def _na(rule_id: str, explanation: str) -> RuleResult:
    return _result(rule_id, RuleStatus.NOT_APPLICABLE, "not applicable", "n/a", explanation)


def buy_headroom_limit(hard_upper_limit: Decimal, buffer_fraction: Decimal) -> Decimal:
    """Return the conservative BUY ceiling: U * (1-b), rounded down to 8 places."""
    if not Decimal(0) <= buffer_fraction <= Decimal(1):
        raise ValueError("headroom buffer must be between zero and one")
    return (hard_upper_limit * (Decimal(1) - buffer_fraction)).quantize(
        Decimal("0.00000001"), rounding=ROUND_FLOOR
    )


def rule_01_account_eligibility(context: GateContext, proposal: TradeProposal) -> RuleResult:
    client = context.client(proposal.client_id)
    if client is None:
        return _result("RULE-01", RuleStatus.FAIL, "unknown client", "active account", "No known client account was found.")
    if client.account_status.value != "active":
        return _result("RULE-01", RuleStatus.FAIL, client.account_status.value, "active", "Inactive accounts cannot trade.")
    side = valid_side(proposal)
    if side == Side.SELL:
        return _result("RULE-01", RuleStatus.PASS, "active; SELL", "active account", "SELL is allowed during a temporary KYC lapse.")
    if side != Side.BUY:
        return _result("RULE-01", RuleStatus.FAIL, proposal.side, "BUY or SELL", "Unknown side fails account eligibility.")
    if not client.kyc_valid:
        return _result("RULE-01", RuleStatus.FAIL, "KYC invalid", "KYC valid for BUY", "BUY requires valid KYC.")
    review_current = context.day <= client.profile_review_due_day
    return _result(
        "RULE-01",
        RuleStatus.PASS if review_current else RuleStatus.FAIL,
        f"KYC valid; review due day {client.profile_review_due_day}",
        f"review current on day {context.day}",
        "Account, KYC, and profile review are current." if review_current else "BUY requires a current profile review.",
    )


def rule_02_order_sanity(context: GateContext, proposal: TradeProposal) -> RuleResult:
    client = context.client(proposal.client_id)
    instrument = context.instrument(proposal.instrument_id)
    portfolio = context.portfolio(proposal.client_id)
    failures: list[str] = []
    if client is None or portfolio is None:
        failures.append("unknown client")
    if instrument is None:
        failures.append("unknown instrument")
    side = valid_side(proposal)
    if side is None:
        failures.append("side must be BUY or SELL")
    if not isinstance(proposal.quantity, int) or proposal.quantity <= 0:
        failures.append("quantity must be a positive integer")
    if not isinstance(proposal.proposed_price_paise, int) or proposal.proposed_price_paise <= 0:
        failures.append("proposed price must be positive integer paise")
    if failures:
        return _result("RULE-02", RuleStatus.FAIL, "; ".join(failures), "known account/instrument; positive lot order", "Order sanity failed: " + "; ".join(failures) + ".")
    assert instrument is not None and portfolio is not None and side is not None
    if proposal.quantity % instrument.lot_size:
        failures.append(f"quantity is not a multiple of lot size {instrument.lot_size}")
    notional = proposal.quantity * proposal.proposed_price_paise
    holding_quantity = next((item.quantity for item in portfolio.holdings if item.instrument_id == instrument.instrument_id), 0)
    full_exit = side == Side.SELL and proposal.quantity == holding_quantity
    if side == Side.SELL and proposal.quantity > holding_quantity:
        failures.append("SELL quantity exceeds current holdings")
    if not full_exit and notional < context.policy.global_policy.minimum_trade_paise:
        failures.append(f"notional {notional} paise is below minimum {context.policy.global_policy.minimum_trade_paise}")
    mark = context.market.instruments.get(instrument.instrument_id)
    if mark is None:
        failures.append("instrument has no current market mark")
    elif proposal.proposed_price_paise > 0:
        collar = min(instrument.price_collar, context.policy.global_policy.order_collar)
        deviation = abs(Decimal(proposal.proposed_price_paise - mark.price_paise) / Decimal(mark.price_paise))
        if deviation > collar:
            failures.append(f"price deviation {deviation} exceeds collar {collar}")
    return _result(
        "RULE-02",
        RuleStatus.FAIL if failures else RuleStatus.PASS,
        f"quantity={proposal.quantity}; lot={instrument.lot_size}; notional={notional}; quote={proposal.proposed_price_paise}",
        f"lot multiple; minimum={context.policy.global_policy.minimum_trade_paise} paise unless full exit; collar={min(instrument.price_collar, context.policy.global_policy.order_collar)}",
        "Order sanity failed: " + "; ".join(failures) + "." if failures else "Known account/instrument; quantity, lot, notional, holdings, and collar checks passed.",
    )


def rule_03_cash_adequacy(context: GateContext, proposal: TradeProposal) -> RuleResult:
    if valid_side(proposal) != Side.BUY:
        return _na("RULE-03", "Cash adequacy for purchase is not applicable to SELL.")
    state = project_portfolio(context, proposal)
    portfolio = context.portfolio(proposal.client_id)
    assert portfolio is not None
    reserve = context.policy.global_policy.liquidity_reserve_paise
    withdrawals = context.withdrawals_due_paise.get(proposal.client_id, 0)
    available = portfolio.cash.amount_paise - reserve - withdrawals
    required = state.trade_cost_paise + state.fee_paise
    passed = available >= required
    return _result("RULE-03", RuleStatus.PASS if passed else RuleStatus.FAIL,
                   f"available={available}; required={required}; projected_cash={state.cash_paise}",
                   f"required <= cash-reserve-withdrawals ({reserve} + {withdrawals} paise)",
                   "Cash covers purchase cost and fees after reserve and scheduled withdrawals." if passed else "BUY cost and fees exceed cash remaining after reserve and scheduled withdrawals.")


def rule_04_suitability(context: GateContext, proposal: TradeProposal) -> RuleResult:
    if valid_side(proposal) != Side.BUY:
        return _na("RULE-04", "Product suitability is a BUY check.")
    client, instrument = context.client(proposal.client_id), context.instrument(proposal.instrument_id)
    if client is None or instrument is None:
        return _result("RULE-04", RuleStatus.FAIL, "client or instrument unavailable", "known suitability data", "Suitability cannot be established; fail closed.")
    profile = context.policy.profiles[client.profile]
    passed = instrument.product_risk <= profile.maximum_product_risk
    return _result("RULE-04", RuleStatus.PASS if passed else RuleStatus.FAIL, instrument.product_risk,
                   profile.maximum_product_risk,
                   "Product risk is within the client's profile limit." if passed else "Product risk exceeds the client's profile limit.")


def rule_05_restrictions(context: GateContext, proposal: TradeProposal) -> RuleResult:
    if valid_side(proposal) != Side.BUY:
        return _na("RULE-05", "BUY restrictions do not prohibit selling a restricted or legacy holding.")
    client, instrument = context.client(proposal.client_id), context.instrument(proposal.instrument_id)
    if client is None or instrument is None:
        return _result("RULE-05", RuleStatus.FAIL, "client or instrument unavailable", "known restriction data", "Restrictions cannot be verified; fail closed.")
    reasons = []
    if proposal.instrument_id in client.excluded_instruments:
        reasons.append("instrument excluded by client")
    if instrument.issuer in client.excluded_issuers:
        reasons.append("issuer excluded by client")
    if instrument.sector and instrument.sector in client.excluded_sectors:
        reasons.append("sector excluded by client")
    if instrument.issuer in context.market.restricted_issuers:
        reasons.append("issuer is globally restricted")
    return _result("RULE-05", RuleStatus.FAIL if reasons else RuleStatus.PASS,
                   ", ".join(reasons) if reasons else "no matching restriction", "no applicable client/global restrictions",
                   "BUY rejected: " + "; ".join(reasons) + "." if reasons else "No global or client restriction blocks this BUY.")


def rule_06_credit_floor(context: GateContext, proposal: TradeProposal) -> RuleResult:
    if valid_side(proposal) != Side.BUY:
        return _na("RULE-06", "Credit rating floor applies to BUY.")
    instrument = context.instrument(proposal.instrument_id)
    client = context.client(proposal.client_id)
    if instrument is None or client is None:
        return _result("RULE-06", RuleStatus.FAIL, "rating/profile unavailable", "known rating/profile", "Credit floor cannot be verified; fail closed.")
    rating = context.market.ratings.get(instrument.instrument_id)
    if rating is None:
        return _result("RULE-06", RuleStatus.FAIL, "missing current rating", "known current rating", "Current instrument rating is unavailable; fail closed.")
    if rating == Rating.SOVEREIGN:
        return _result("RULE-06", RuleStatus.PASS, rating.value, "sovereign exempt", "Sovereign exposure is exempt from the non-sovereign rating floor.")
    minimum = context.policy.profiles[client.profile].minimum_non_sovereign_rating
    passed = rating_rank(rating) >= rating_rank(minimum)
    return _result("RULE-06", RuleStatus.PASS if passed else RuleStatus.FAIL, rating.value, minimum.value,
                   "Current rating meets the profile floor." if passed else "Current rating is below the profile's minimum non-sovereign rating.")


def rule_07_asset_class_bands(context: GateContext, proposal: TradeProposal) -> RuleResult:
    state = project_portfolio(context, proposal)
    violations = {scope: item for (rule_id, scope), item in portfolio_violations(context, state).items() if rule_id == "RULE-07"}
    upper_failures: list[str] = []
    side = valid_side(proposal)
    client = context.client(proposal.client_id)
    assert client is not None
    profile = context.policy.profiles[client.profile]
    for name in ("equity", "debt", "gold", "cash_liquid"):
        band = getattr(profile, name)
        observed = state.allocation_weights[name]
        if observed < band.lower or observed > band.upper:
            continue
        if side == Side.BUY and name in context.policy.global_policy.buy_headroom:
            buffer = context.policy.global_policy.buy_headroom[name]
            buy_limit = buy_headroom_limit(band.upper, buffer)
            if observed > buy_limit:
                upper_failures.append(f"{name} {observed} exceeds buffered BUY ceiling {buy_limit}")
    failures = [f"{scope}: observed={item.observed} limit={item.limit}" for scope, item in violations.items()] + upper_failures
    return _result("RULE-07", RuleStatus.FAIL if failures else RuleStatus.PASS,
                   f"weights={state.allocation_weights}; violations={failures or 'none'}",
                   "profile hard bands; BUY upper ceilings apply configured headroom",
                   "Post-trade asset allocation is within applicable bands." if not failures else "Asset-class band check failed: " + "; ".join(failures) + ".")


def rule_08_issuer_cap(context: GateContext, proposal: TradeProposal) -> RuleResult:
    state = project_portfolio(context, proposal)
    failures = [item for (rule_id, _), item in portfolio_violations(context, state).items() if rule_id == "RULE-08"]
    return _result("RULE-08", RuleStatus.FAIL if failures else RuleStatus.PASS,
                   [(item.scope_id, item.observed) for item in failures] or "no issuer over cap",
                   "profile non-sovereign issuer cap; sovereign/diversified exposure exempt",
                   "Issuer exposures are within the profile cap." if not failures else "Post-trade issuer exposure exceeds the cap.")


def rule_09_instrument_cap(context: GateContext, proposal: TradeProposal) -> RuleResult:
    state = project_portfolio(context, proposal)
    failures = [item for (rule_id, _), item in portfolio_violations(context, state).items() if rule_id == "RULE-09"]
    return _result("RULE-09", RuleStatus.FAIL if failures else RuleStatus.PASS,
                   [(item.scope_id, item.observed) for item in failures] or "no instrument over cap",
                   "profile non-diversified instrument cap; sovereign/diversified exempt",
                   "Non-diversified instrument exposures are within the cap." if not failures else "Post-trade instrument exposure exceeds the cap.")


def rule_10_sector_cap(context: GateContext, proposal: TradeProposal) -> RuleResult:
    state = project_portfolio(context, proposal)
    failures = [item for (rule_id, _), item in portfolio_violations(context, state).items() if rule_id == "RULE-10"]
    return _result("RULE-10", RuleStatus.FAIL if failures else RuleStatus.PASS,
                   [(item.scope_id, item.observed) for item in failures] or "no sector over cap",
                   "profile single-stock equity sector cap",
                   "Single-stock sector exposure is within the cap." if not failures else "Post-trade single-stock sector exposure exceeds the cap.")


def rule_11_duration(context: GateContext, proposal: TradeProposal) -> RuleResult:
    instrument = context.instrument(proposal.instrument_id)
    side = valid_side(proposal)
    if instrument is None:
        return _result("RULE-11", RuleStatus.FAIL, "instrument unavailable", "known instrument", "Duration cannot be verified; fail closed.")
    debt_instrument = instrument.asset_class in (AssetClass.DEBT, AssetClass.DIVERSIFIED_DEBT)
    if not debt_instrument or (side != Side.BUY and not (proposal.corrective and side == Side.SELL)):
        return _na("RULE-11", "Duration applies to debt BUYs and corrective debt SELLs.")
    state = project_portfolio(context, proposal)
    failures = [item for (rule_id, _), item in portfolio_violations(context, state).items() if rule_id == "RULE-11"]
    client = context.client(proposal.client_id)
    assert client is not None
    limit = context.policy.profiles[client.profile].maximum_modified_duration_years
    return _result("RULE-11", RuleStatus.FAIL if failures else RuleStatus.PASS,
                   state.duration_years, limit,
                   "Projected modified debt duration is within the profile limit." if not failures else "Projected modified debt duration exceeds the profile limit.")


def rule_12_liquidity(context: GateContext, proposal: TradeProposal) -> RuleResult:
    state = project_portfolio(context, proposal)
    instrument = context.instrument(proposal.instrument_id)
    client = context.client(proposal.client_id)
    mark = context.market.instruments.get(proposal.instrument_id)
    if instrument is None or client is None or mark is None:
        return _result("RULE-12", RuleStatus.FAIL, "liquidity inputs unavailable", "known instrument/client/market", "Liquidity cannot be verified; fail closed.")
    side = valid_side(proposal)
    order_value = proposal.quantity * mark.price_paise
    participation_limit = int((Decimal(mark.daily_capacity_paise) * context.policy.global_policy.daily_capacity_participation).to_integral_value(rounding=ROUND_FLOOR))
    minimum = context.policy.profiles[client.profile].minimum_five_day_liquidatable
    liquidity_failures = [item for (rule_id, _), item in portfolio_violations(context, state).items() if rule_id == "RULE-12"]
    passed = order_value <= participation_limit and not liquidity_failures
    return _result("RULE-12", RuleStatus.PASS if passed else RuleStatus.FAIL,
                   f"order_value={order_value}; five_day_ratio={state.liquidatable_ratio}",
                   f"participation_limit={participation_limit}; minimum_five_day_ratio={minimum}",
                   "Order respects participation and projected five-day liquidity." if passed else "Order exceeds participation capacity or projected liquidatability is below the profile minimum.")


def rule_13_churn(context: GateContext, proposal: TradeProposal) -> RuleResult:
    policy = context.policy.global_policy
    if proposal.corrective and policy.cure_trade_churn_exemptions:
        return _na("RULE-13", "Policy explicitly exempts this corrective proposal from churn limits.")
    month = context.day // policy.simulation_month_days
    same_month = [item for item in context.trade_history if item.client_id == proposal.client_id and item.day // policy.simulation_month_days == month]
    failures: list[str] = []
    if len(same_month) >= policy.maximum_trades_per_client_month:
        failures.append(f"monthly trade count {len(same_month)} has reached {policy.maximum_trades_per_client_month}")
    side = valid_side(proposal)
    if side is not None:
        for item in context.trade_history:
            if (item.client_id == proposal.client_id and item.instrument_id == proposal.instrument_id
                    and item.side != side and 0 <= context.day - item.day < policy.opposite_side_lockout_days):
                failures.append(f"opposite-side trade on day {item.day} is within lockout")
                break
    state = project_portfolio(context, proposal)
    recent_fees = [item for item in context.fee_history if context.day - item.day < 252]
    fee_total = sum(item.fee_paise for item in recent_fees) + state.fee_paise
    nav_samples = [item.nav_paise for item in recent_fees if item.nav_paise > 0]
    current_nav = context.valuation(proposal.client_id)
    if current_nav is None:
        raise ValueError("current portfolio valuation unavailable")
    average_nav = (sum(nav_samples) // len(nav_samples)) if nav_samples else current_nav.nav_paise
    fee_limit = int((Decimal(average_nav) * policy.annual_fee_budget_ratio).to_integral_value(rounding=ROUND_FLOOR))
    if fee_total > fee_limit:
        failures.append(f"rolling fee total {fee_total} exceeds budget {fee_limit}")
    return _result("RULE-13", RuleStatus.FAIL if failures else RuleStatus.PASS,
                   f"month_count={len(same_month)}; rolling_fees={fee_total}",
                   f"max_monthly={policy.maximum_trades_per_client_month}; lockout_days={policy.opposite_side_lockout_days}; fee_budget={fee_limit}",
                   "Churn limits are satisfied." if not failures else "Churn check failed: " + "; ".join(failures) + ".")


def rule_14_freshness_idempotency(context: GateContext, proposal: TradeProposal) -> RuleResult:
    failures = []
    if not proposal.order_id:
        failures.append("order ID is empty")
    elif proposal.order_id in context.seen_order_ids:
        failures.append("order ID has already been used")
    portfolio = context.portfolio(proposal.client_id)
    if portfolio is None:
        failures.append("portfolio is unknown")
    elif proposal.portfolio_version != portfolio.version:
        failures.append(f"portfolio version {proposal.portfolio_version} is stale; current={portfolio.version}")
    if proposal.simulation_day != context.day or context.market.day != context.day:
        failures.append(f"proposal/market day does not match current day {context.day}")
    return _result("RULE-14", RuleStatus.FAIL if failures else RuleStatus.PASS,
                   f"order_id={proposal.order_id}; version={proposal.portfolio_version}; day={proposal.simulation_day}",
                   f"unique order ID; current version/day={getattr(portfolio, 'version', 'unknown')}/{context.day}",
                   "Order is unique and current." if not failures else "Freshness/idempotency failed: " + "; ".join(failures) + ".")


def rule_15_market_capacity(context: GateContext, proposal: TradeProposal) -> RuleResult:
    mark = context.market.instruments.get(proposal.instrument_id)
    if mark is None:
        return _result("RULE-15", RuleStatus.FAIL, "market capacity unavailable", "known instrument mark", "Capacity cannot be verified; fail closed.")
    remaining = context.remaining_capacity_paise.get(proposal.instrument_id, mark.daily_capacity_paise)
    order_value = proposal.quantity * mark.price_paise
    passed = proposal.quantity > 0 and order_value <= remaining
    return _result("RULE-15", RuleStatus.PASS if passed else RuleStatus.FAIL,
                   f"quantity={proposal.quantity}; reference_notional={order_value}", remaining,
                   "Proposed notional fits remaining daily instrument capacity." if passed else "Proposed order exceeds remaining daily instrument capacity.")


RULE_FUNCTIONS: tuple[Callable[[GateContext, TradeProposal], RuleResult], ...] = (
    rule_01_account_eligibility,
    rule_02_order_sanity,
    rule_03_cash_adequacy,
    rule_04_suitability,
    rule_05_restrictions,
    rule_06_credit_floor,
    rule_07_asset_class_bands,
    rule_08_issuer_cap,
    rule_09_instrument_cap,
    rule_10_sector_cap,
    rule_11_duration,
    rule_12_liquidity,
    rule_13_churn,
    rule_14_freshness_idempotency,
    rule_15_market_capacity,
)
