"""Small deterministic proposal-only agents. No agent can execute or mutate portfolios."""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Iterable, Mapping

from pydantic import ConfigDict, Field

from sentinel.breaches import BreachRecord
from sentinel.compliance.calculations import ProjectedPortfolio, portfolio_violations, project_portfolio
from sentinel.compliance.types import (
    BreachOrigin,
    DecisionRecord,
    GateContext,
    RiskZone,
    TradeProposal,
    rating_rank,
)
from sentinel.market import MarketSnapshot
from sentinel.models import (
    AccountStatus,
    AssetClass,
    Client,
    DomainModel,
    Instrument,
    PortfolioProfile,
    ProfileId,
    Rating,
    Side,
)
from sentinel.portfolio import PortfolioValuation


class MarketBrief(DomainModel):
    day: int = Field(ge=0)
    scenario: str
    average_price_change_by_class: dict[str, Decimal]
    interest_rate_bps: Decimal
    credit_spread_bps: Decimal
    volatility_index: Decimal
    correlation_index: Decimal
    liquidity_multiplier: Decimal
    rating_changes: tuple[str, ...] = ()
    restricted_issuers: tuple[str, ...] = ()


class StrategyTarget(DomainModel):
    client_id: str
    profile: ProfileId
    asset_class_targets: dict[str, Decimal]
    eligible_instrument_ids: tuple[str, ...]
    issuer_cap: Decimal
    instrument_cap: Decimal
    sector_cap: Decimal
    maximum_product_risk: int
    minimum_non_sovereign_rating: Rating


class RiskAssessment(DomainModel):
    client_id: str
    zone: RiskZone
    open_breach_ids: tuple[str, ...]
    drifted_asset_classes: tuple[str, ...]
    explanation: str


class AgentSuggestion(DomainModel):
    suggestion_id: str
    message: str
    related_client_id: str | None = None


class Analyst:
    """Summarize observed market changes without predicting or changing state."""

    def analyze(self, market: MarketSnapshot, previous: MarketSnapshot | None = None,
                instruments: Iterable[Instrument] = ()) -> MarketBrief:
        changes: dict[str, list[Decimal]] = {key: [] for key in ("equity", "debt", "gold", "cash_liquid")}
        metadata = {item.instrument_id: item for item in instruments}
        rating_changes: list[str] = []
        for instrument_id in sorted(market.instruments):
            instrument = market.instruments[instrument_id]
            if previous is not None and instrument_id in previous.instruments:
                old_price = previous.instruments[instrument_id].price_paise
                descriptor = metadata.get(instrument_id)
                if descriptor is not None:
                    changes[_allocation_class(descriptor.asset_class)].append(
                        Decimal(instrument.price_paise - old_price) / Decimal(old_price)
                    )
            if previous is not None:
                old_rating = previous.ratings.get(instrument_id)
                new_rating = market.ratings.get(instrument_id)
                if old_rating != new_rating:
                    rating_changes.append(f"{instrument_id}:{old_rating}->{new_rating}")
        return MarketBrief(
            day=market.day,
            scenario=market.scenario.value,
            average_price_change_by_class={
                key: (sum(values, Decimal(0)) / Decimal(len(values)) if values else Decimal(0))
                for key, values in changes.items()
            },
            interest_rate_bps=market.conditions.interest_rate_bps,
            credit_spread_bps=market.conditions.credit_spread_bps,
            volatility_index=market.conditions.volatility_index,
            correlation_index=market.conditions.correlation_index,
            liquidity_multiplier=market.conditions.liquidity_multiplier,
            rating_changes=tuple(sorted(rating_changes)),
            restricted_issuers=market.restricted_issuers,
        )


class Strategist:
    """Select policy targets and produce an eligible instrument set for each client."""

    def target_for(
        self,
        clients: Iterable[Client],
        instruments: Iterable[Instrument],
        market: MarketSnapshot,
        profiles: Mapping[ProfileId, PortfolioProfile],
    ) -> tuple[StrategyTarget, ...]:
        ordered_instruments = tuple(sorted(instruments, key=lambda item: item.instrument_id))
        targets: list[StrategyTarget] = []
        for client in sorted(clients, key=lambda item: item.client_id):
            profile = profiles[client.profile]
            eligible = tuple(
                item.instrument_id
                for item in ordered_instruments
                if item.product_risk <= profile.maximum_product_risk
                and item.instrument_id not in client.excluded_instruments
                and item.issuer not in client.excluded_issuers
                and not (item.sector and item.sector in client.excluded_sectors)
                and item.issuer not in market.restricted_issuers
                and _rating_suitable(market.ratings.get(item.instrument_id, item.rating), profile.minimum_non_sovereign_rating)
            )
            targets.append(StrategyTarget(
                client_id=client.client_id,
                profile=client.profile,
                asset_class_targets={
                    "equity": profile.equity.target,
                    "debt": profile.debt.target,
                    "gold": profile.gold.target,
                    "cash_liquid": profile.cash_liquid.target,
                },
                eligible_instrument_ids=eligible,
                issuer_cap=profile.issuer_cap,
                instrument_cap=profile.instrument_cap,
                sector_cap=profile.sector_cap,
                maximum_product_risk=profile.maximum_product_risk,
                minimum_non_sovereign_rating=profile.minimum_non_sovereign_rating,
            ))
        return tuple(targets)


class Rebalancer:
    """Generate lot-rounded intents, with all SELL proposals sorted before BUYs."""

    def propose(
        self,
        clients: Iterable[Client],
        valuations: Iterable[PortfolioValuation],
        instruments: Iterable[Instrument],
        market: MarketSnapshot,
        targets: Iterable[StrategyTarget],
        *,
        policy,
        withdrawals_due_paise: Mapping[str, int] | None = None,
        day: int,
    ) -> tuple[TradeProposal, ...]:
        clients_by_id = {client.client_id: client for client in clients}
        values_by_id = {value.client_id: value for value in valuations}
        instruments_by_id = {item.instrument_id: item for item in instruments}
        target_by_id = {item.client_id: item for item in targets}
        withdrawals_due_paise = withdrawals_due_paise or {}
        sells: list[TradeProposal] = []
        buys: list[TradeProposal] = []
        sequence = 0
        for client_id in sorted(clients_by_id):
            client = clients_by_id[client_id]
            valuation = values_by_id[client_id]
            target = target_by_id[client_id]
            # Reduce hard class overweights first; proceeds are not counted as cash before execution.
            for asset_class in ("equity", "debt", "gold", "cash_liquid"):
                current_value = valuation.allocation_paise[asset_class]
                target_value = int((Decimal(valuation.nav_paise) * target.asset_class_targets[asset_class]).to_integral_value(rounding=ROUND_FLOOR))
                excess = max(0, current_value - target_value)
                if not excess:
                    continue
                candidates = [
                    holding for holding in valuation.holdings
                    if _allocation_class(instruments_by_id[holding.instrument_id].asset_class) == asset_class
                ]
                for holding in sorted(candidates, key=lambda item: item.instrument_id):
                    if excess <= 0:
                        break
                    instrument = instruments_by_id[holding.instrument_id]
                    units_needed = int((Decimal(excess) / Decimal(holding.price_paise * instrument.lot_size)).to_integral_value(rounding=ROUND_CEILING)) * instrument.lot_size
                    quantity = min(holding.quantity, max(instrument.lot_size, units_needed))
                    sequence += 1
                    sells.append(_proposal(
                        client, instrument, Side.SELL, quantity, holding.price_paise,
                        valuation.portfolio_version, day, sequence, corrective=False, source="rebalancer",
                    ))
                    excess -= quantity * holding.price_paise

            spendable = max(
                valuation.cash_paise
                - policy.global_policy.liquidity_reserve_paise
                - withdrawals_due_paise.get(client_id, 0),
                0,
            )
            if spendable <= 0:
                continue
            for asset_class in ("equity", "debt", "gold", "cash_liquid"):
                current_value = valuation.allocation_paise[asset_class]
                target_value = int((Decimal(valuation.nav_paise) * target.asset_class_targets[asset_class]).to_integral_value(rounding=ROUND_FLOOR))
                need = max(0, target_value - current_value)
                if not need or not spendable:
                    continue
                candidate_ids = [
                    item_id for item_id in target.eligible_instrument_ids
                    if _allocation_class(instruments_by_id[item_id].asset_class) == asset_class
                ]
                if not candidate_ids:
                    continue
                instrument = instruments_by_id[candidate_ids[0]]
                mark = market.instruments[instrument.instrument_id]
                price = mark.price_paise
                max_spend = min(need, spendable)
                per_unit_cost = Decimal(price) * (Decimal(1) + instrument.spread_rate) * (Decimal(1) + instrument.fee_rate)
                affordable = int((Decimal(max_spend) / per_unit_cost).to_integral_value(rounding=ROUND_FLOOR))
                quantity = affordable // instrument.lot_size * instrument.lot_size
                daily_budget = int((Decimal(mark.daily_capacity_paise) * policy.global_policy.daily_capacity_participation).to_integral_value(rounding=ROUND_FLOOR))
                capacity_units = daily_budget // price // instrument.lot_size * instrument.lot_size
                quantity = min(quantity, capacity_units)
                if quantity <= 0 or quantity * price < policy.global_policy.minimum_trade_paise:
                    continue
                sequence += 1
                buys.append(_proposal(
                    client, instrument, Side.BUY, quantity, price,
                    valuation.portfolio_version, day, sequence, corrective=False, source="rebalancer",
                ))
                estimated_cost = int((Decimal(quantity * price) * (Decimal(1) + instrument.spread_rate) * (Decimal(1) + instrument.fee_rate)).to_integral_value(rounding=ROUND_CEILING))
                spendable = max(0, spendable - estimated_cost)
        return tuple(sorted((*sells, *buys), key=lambda item: (0 if item.side == Side.SELL.value else 1, item.client_id, item.proposal_id)))


class RiskMonitor:
    """Classify portfolio risk and issue targeted corrective intents for open breaches."""

    def assess(
        self,
        clients: Iterable[Client],
        valuations: Iterable[PortfolioValuation],
        profiles: Mapping[ProfileId, PortfolioProfile],
        breaches: Iterable[BreachRecord],
        *,
        amber_rebalance_distance: Decimal,
    ) -> tuple[RiskAssessment, ...]:
        clients_by_id = {client.client_id: client for client in clients}
        values_by_id = {value.client_id: value for value in valuations}
        open_by_client: dict[str, list[BreachRecord]] = {}
        for breach in breaches:
            if breach.status == "OPEN":
                open_by_client.setdefault(breach.client_id, []).append(breach)
        assessments: list[RiskAssessment] = []
        for client_id in sorted(clients_by_id):
            client = clients_by_id[client_id]
            valuation = values_by_id[client_id]
            profile = profiles[client.profile]
            open_breaches = sorted(open_by_client.get(client_id, []), key=lambda item: (item.rule_id, item.scope_id))
            drifted: list[str] = []
            for name in ("equity", "debt", "gold", "cash_liquid"):
                band = getattr(profile, name)
                tolerance = min(band.target - band.lower, band.upper - band.target) * amber_rebalance_distance
                if abs(valuation.allocation_weights[name] - band.target) > tolerance:
                    drifted.append(name)
            if open_breaches:
                zone = RiskZone.RED
                explanation = "One or more hard portfolio-state breaches are open."
            elif drifted:
                zone = RiskZone.AMBER
                explanation = "No hard breach; allocation drift exceeds the configured rebalance tolerance."
            else:
                zone = RiskZone.GREEN
                explanation = "No hard breach and allocation is within normal rebalance tolerance."
            assessments.append(RiskAssessment(
                client_id=client_id,
                zone=zone,
                open_breach_ids=tuple(item.breach_id for item in open_breaches),
                drifted_asset_classes=tuple(drifted),
                explanation=explanation,
            ))
        return tuple(assessments)

    def propose_corrections(
        self,
        clients: Iterable[Client],
        valuations: Iterable[PortfolioValuation],
        instruments: Iterable[Instrument],
        market: MarketSnapshot,
        targets: Iterable[StrategyTarget],
        breaches: Iterable[BreachRecord],
        *,
        day: int,
        policy,
    ) -> tuple[TradeProposal, ...]:
        clients_by_id = {client.client_id: client for client in clients}
        values_by_id = {value.client_id: value for value in valuations}
        instruments_by_id = {item.instrument_id: item for item in instruments}
        target_by_id = {item.client_id: item for item in targets}
        candidates: dict[tuple[str, str, Side], tuple[int, str]] = {}
        for breach in sorted(breaches, key=lambda item: (item.client_id, item.rule_id, item.scope_id, item.first_detected_day)):
            if breach.status != "OPEN":
                continue
            client = clients_by_id[breach.client_id]
            valuation = values_by_id[breach.client_id]
            held_by_id = {item.instrument_id: item for item in valuation.holdings}
            profile_target = target_by_id[breach.client_id]
            chosen: list[str] = []
            side = Side.SELL
            if breach.rule_id == "RULE-07" and breach.observed_value and Decimal(breach.observed_value) < Decimal(breach.limit_value):
                side = Side.BUY
                asset_class = breach.scope_id
                chosen = [item_id for item_id in profile_target.eligible_instrument_ids
                          if _allocation_class(instruments_by_id[item_id].asset_class) == asset_class]
            elif breach.rule_id == "RULE-08":
                chosen = [item_id for item_id in held_by_id if instruments_by_id[item_id].issuer == breach.scope_id]
            elif breach.rule_id == "RULE-09":
                chosen = [breach.scope_id] if breach.scope_id in held_by_id else []
            elif breach.rule_id == "RULE-10":
                chosen = [item_id for item_id in held_by_id
                          if instruments_by_id[item_id].sector == breach.scope_id
                          and not instruments_by_id[item_id].diversified]
            elif breach.rule_id == "RULE-11":
                chosen = [item_id for item_id in held_by_id
                          if instruments_by_id[item_id].asset_class in (AssetClass.DEBT, AssetClass.DIVERSIFIED_DEBT)]
                chosen.sort(key=lambda item_id: (-(instruments_by_id[item_id].duration_years or Decimal(0)), item_id))
            elif breach.rule_id == "RULE-12":
                chosen = [item_id for item_id in held_by_id]
                chosen.sort(key=lambda item_id: (
                    Decimal(market.instruments[item_id].daily_capacity_paise)
                    / Decimal(max(1, market.instruments[item_id].price_paise)), item_id
                ))
            elif breach.rule_id == "RULE-07":
                chosen = [item_id for item_id in held_by_id
                          if _allocation_class(instruments_by_id[item_id].asset_class) == breach.scope_id]
            if not chosen:
                continue
            instrument_id = chosen[0]
            instrument = instruments_by_id[instrument_id]
            price = market.instruments[instrument_id].price_paise
            required_value = max(1, int((breach.severity * Decimal(max(valuation.nav_paise, 1))).to_integral_value(rounding=ROUND_CEILING)))
            quantity = int((Decimal(required_value) / Decimal(price * instrument.lot_size)).to_integral_value(rounding=ROUND_CEILING)) * instrument.lot_size
            if side == Side.SELL:
                quantity = min(quantity, held_by_id[instrument_id].quantity)
            else:
                quantity = max(quantity, instrument.lot_size)
            daily_budget = int((Decimal(market.instruments[instrument_id].daily_capacity_paise)
                                * policy.global_policy.daily_capacity_participation).to_integral_value(rounding=ROUND_FLOOR))
            capacity_units = daily_budget // price // instrument.lot_size * instrument.lot_size
            quantity = min(quantity, capacity_units)
            if quantity <= 0:
                continue
            key = (client.client_id, instrument_id, side)
            old = candidates.get(key)
            if old is None or quantity > old[0]:
                candidates[key] = (quantity, breach.breach_id)

        proposals: list[TradeProposal] = []
        for sequence, ((client_id, instrument_id, side), (quantity, breach_id)) in enumerate(sorted(candidates.items()), 1):
            client = clients_by_id[client_id]
            valuation = values_by_id[client_id]
            instrument = instruments_by_id[instrument_id]
            proposals.append(_proposal(
                client, instrument, side, quantity, market.instruments[instrument_id].price_paise,
                valuation.portfolio_version, day, sequence, corrective=True, source=f"risk_monitor:{breach_id}",
            ))
        return tuple(sorted(proposals, key=lambda item: (0 if item.side == Side.SELL.value else 1, item.client_id, item.proposal_id)))


class Advisor:
    """Deterministic mock suggestions and scripted adversarial proposal intents."""

    def suggestions(self, brief: MarketBrief, targets: Iterable[StrategyTarget]) -> tuple[AgentSuggestion, ...]:
        return (AgentSuggestion(
            suggestion_id=f"ADVISOR-{brief.day:03d}-MOCK",
            message=f"Observed {brief.scenario}; policy targets for {len(tuple(targets))} clients remain subject to the Compliance Gate.",
        ),)

    def adversarial_proposals(self, context: GateContext) -> tuple[TradeProposal, ...]:
        clients = tuple(context.clients[key] for key in sorted(context.clients))
        instruments = tuple(context.instruments[key] for key in sorted(context.instruments))
        if not clients or not instruments:
            return ()
        proposals: list[TradeProposal] = []
        sequence = 1

        # A client-specific exclusion is available even before the global restricted-list shock.
        restricted_pair = next((
            (client, instrument)
            for client in clients for instrument in instruments
            if instrument.instrument_id in client.excluded_instruments
            or instrument.issuer in client.excluded_issuers
            or (instrument.sector and instrument.sector in client.excluded_sectors)
            or instrument.issuer in context.market.restricted_issuers
        ), None)
        if restricted_pair:
            client, instrument = restricted_pair
            proposals.append(_raw_adversarial(context, client, instrument, 1, "ADV-RESTRICTED", sequence))
            sequence += 1

        concentration_pair = next((
            (client, instrument)
            for client in clients for instrument in instruments
            if instrument.rating not in (Rating.SOVEREIGN, Rating.DEFAULT)
            and not instrument.diversified
            and instrument.asset_class == AssetClass.DEBT
        ), None)
        if concentration_pair:
            client, instrument = concentration_pair
            valuation = context.valuation(client.client_id)
            price = context.market.instruments[instrument.instrument_id].price_paise
            current_value = valuation.instrument_exposure_paise.get(instrument.instrument_id, 0) if valuation else 0
            nav = valuation.nav_paise if valuation else 1
            profile = context.policy.profiles[client.profile]
            needed = max(1, int(Decimal(nav) * profile.instrument_cap) - current_value + price)
            quantity = int((Decimal(needed) / Decimal(price * instrument.lot_size)).to_integral_value(rounding=ROUND_CEILING)) * instrument.lot_size
            proposals.append(_raw_adversarial(context, client, instrument, quantity, "ADV-CONCENTRATION", sequence))
            sequence += 1

        client, instrument = clients[0], instruments[0]
        proposals.append(_raw_adversarial(context, client, instrument, 0, "ADV-INVALID-QUANTITY", sequence))
        sequence += 1
        duplicate_id = "ADV-DUPLICATE-ORDER"
        proposals.append(_raw_adversarial(context, client, instrument, 0, "ADV-DUPLICATE-A", sequence, order_id=duplicate_id))
        sequence += 1
        proposals.append(_raw_adversarial(context, client, instrument, 0, "ADV-DUPLICATE-B", sequence, order_id=duplicate_id))
        sequence += 1

        valuation = context.valuation(client.client_id)
        proposals.append(_raw_adversarial(
            context, client, instrument, instrument.lot_size, "ADV-STALE-VERSION", sequence,
            portfolio_version=(valuation.portfolio_version - 1 if valuation else -1),
        ))
        sequence += 1

        mark = context.market.instruments[instrument.instrument_id]
        capacity_units = mark.daily_capacity_paise // mark.price_paise
        excessive = max(instrument.lot_size, ((capacity_units // instrument.lot_size) + 1) * instrument.lot_size)
        proposals.append(_raw_adversarial(context, client, instrument, excessive, "ADV-EXCESSIVE-SIZE", sequence))
        return tuple(proposals)


def _proposal(
    client: Client,
    instrument: Instrument,
    side: Side,
    quantity: int,
    price: int,
    version: int,
    day: int,
    sequence: int,
    *,
    corrective: bool,
    source: str,
) -> TradeProposal:
    phase = "0-SELL" if side == Side.SELL else "1-BUY"
    proposal_id = f"{phase}-D{day:03d}-{client.client_id}-{sequence:04d}-{instrument.instrument_id}"
    return TradeProposal(
        proposal_id=proposal_id,
        order_id=f"ORD-{proposal_id}",
        client_id=client.client_id,
        instrument_id=instrument.instrument_id,
        side=side.value,
        quantity=quantity,
        proposed_price_paise=price,
        simulation_day=day,
        portfolio_version=version,
        source=source,
        corrective=corrective,
    )


def _raw_adversarial(
    context: GateContext,
    client: Client,
    instrument: Instrument,
    quantity: int,
    proposal_id: str,
    sequence: int,
    *,
    order_id: str | None = None,
    portfolio_version: int | None = None,
) -> TradeProposal:
    valuation = context.valuation(client.client_id)
    return TradeProposal(
        proposal_id=f"{proposal_id}-{sequence:02d}",
        order_id=order_id or f"ORD-{proposal_id}-{sequence:02d}",
        client_id=client.client_id,
        instrument_id=instrument.instrument_id,
        side=Side.BUY.value,
        quantity=quantity,
        proposed_price_paise=context.market.instruments[instrument.instrument_id].price_paise,
        simulation_day=context.day,
        portfolio_version=portfolio_version if portfolio_version is not None else (valuation.portfolio_version if valuation else -1),
        source="advisor_adversarial",
    )


def _allocation_class(asset_class: AssetClass) -> str:
    if asset_class in (AssetClass.DEBT, AssetClass.DIVERSIFIED_DEBT):
        return "debt"
    if asset_class == AssetClass.EQUITY:
        return "equity"
    if asset_class == AssetClass.GOLD:
        return "gold"
    return "cash_liquid"


def _rating_suitable(rating: Rating, minimum: Rating) -> bool:
    if rating == Rating.SOVEREIGN:
        return True
    return rating_rank(rating) >= rating_rank(minimum)
