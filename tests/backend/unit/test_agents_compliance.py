from dataclasses import replace
from decimal import Decimal

from sentinel.agents import Analyst, Advisor, Rebalancer, RiskMonitor, Strategist
from sentinel.breaches import BreachTracker
from sentinel.compliance import ComplianceGate
from sentinel.compliance.rules import RULE_FUNCTIONS, buy_headroom_limit
from sentinel.compliance.types import DecisionOutcome, GateContext, RuleStatus, TradeProposal
from sentinel.config import load_policy
from sentinel.market import MarketConditions
from sentinel.models import AllocationBand, PortfolioProfile, Side
from sentinel.simulation import SimulationEngine
from sentinel.synthetic import load_synthetic_universe


def _context():
    instruments, clients = load_synthetic_universe(seed=37)
    engine = SimulationEngine(seed=37, clients=(clients[0],), instruments=instruments)
    day = engine.step()
    return engine, day, GateContext(
        clients={client.client_id: client for client in day.clients},
        portfolios={client.client_id: client.portfolio for client in day.clients},
        valuations={value.client_id: value for value in day.portfolios},
        instruments={item.instrument_id: item for item in instruments},
        market=day.market,
        policy=engine.policy,
        day=day.day,
    )


def _proposal(context, *, proposal_id="TEST", **overrides):
    client = next(iter(context.clients.values()))
    instrument = next(iter(context.instruments.values()))
    mark = context.market.instruments[instrument.instrument_id]
    values = dict(
        proposal_id=proposal_id, order_id=f"ORD-{proposal_id}", client_id=client.client_id,
        instrument_id=instrument.instrument_id, side=Side.BUY.value,
        quantity=instrument.lot_size * max(1, context.policy.global_policy.minimum_trade_paise // mark.price_paise // instrument.lot_size + 1),
        proposed_price_paise=mark.price_paise, simulation_day=context.day,
        portfolio_version=client.portfolio.version,
    )
    values.update(overrides)
    return TradeProposal(**values)


def test_gate_emits_individual_results_for_all_fifteen_rules():
    _, _, context = _context()
    decision = ComplianceGate().evaluate(_proposal(context), context)
    assert tuple(result.rule_id for result in decision.rule_results) == tuple(f"RULE-{i:02d}" for i in range(1, 16))
    assert len(RULE_FUNCTIONS) == 15
    assert all(result.explanation and result.observed_value and result.limit for result in decision.rule_results)


def test_buy_headroom_example_is_calculated_conservatively():
    assert buy_headroom_limit(Decimal("0.52"), Decimal("0.06")) == Decimal("0.48880000")
    assert buy_headroom_limit(Decimal("0.52"), Decimal("0")) == Decimal("0.52000000")


def test_gate_rejects_invalid_restricted_stale_and_duplicate_proposals():
    _, _, context = _context()
    gate = ComplianceGate()
    invalid = gate.evaluate(_proposal(context, proposal_id="BAD", quantity=0), context)
    assert invalid.outcome == DecisionOutcome.REJECTED
    assert next(row for row in invalid.rule_results if row.rule_id == "RULE-02").status == RuleStatus.FAIL
    stale = gate.evaluate(_proposal(context, proposal_id="STALE", portfolio_version=-1), context)
    assert next(row for row in stale.rule_results if row.rule_id == "RULE-14").status == RuleStatus.FAIL
    duplicate = gate.evaluate(_proposal(context, proposal_id="DUP", order_id="ORD-BAD"),
                              replace(context, seen_order_ids=frozenset({"ORD-BAD"})))
    assert next(row for row in duplicate.rule_results if row.rule_id == "RULE-14").status == RuleStatus.FAIL


def test_agents_only_propose_and_simulation_gate_does_not_change_portfolios():
    engine, day, _ = _context()
    original = tuple(client.portfolio for client in day.clients)
    brief = Analyst().analyze(day.market, instruments=day.clients and engine.instruments)
    targets = Strategist().target_for(day.clients, engine.instruments, day.market, engine.policy.profiles)
    proposals = Rebalancer().propose(day.clients, day.portfolios, engine.instruments, day.market, targets,
                                     policy=engine.policy, day=day.day)
    assessments = RiskMonitor().assess(day.clients, day.portfolios, engine.policy.profiles, (),
                                       amber_rebalance_distance=engine.policy.global_policy.amber_rebalance_distance)
    suggestions = Advisor().suggestions(brief, targets)
    assert brief.day == day.day and targets and assessments and suggestions
    assert isinstance(proposals, tuple)
    assert tuple(client.portfolio for client in day.clients) == original
    # The integrated sequence retains proposals and decisions but never records a fill.
    assert day.proposals and day.decisions
    assert tuple(client.portfolio.version for client in day.clients) == tuple(p.version for p in original)


def test_adversarial_mode_records_gate_rejections_without_execution():
    instruments, clients = load_synthetic_universe(seed=11)
    engine = SimulationEngine(seed=11, clients=(clients[0],), instruments=instruments, adversarial_mode=True)
    day = engine.step()
    malicious = [row for row in day.decisions if row.proposal_id.startswith("ADV-")]
    assert malicious
    assert any(row.outcome == DecisionOutcome.REJECTED for row in malicious)
    assert all(row.outcome == DecisionOutcome.REJECTED for row in malicious)
    executed_order_ids = {fill.order_id for fill in day.fills}
    assert not any(row.order_id in executed_order_ids for row in malicious)


def test_breach_tracker_keeps_separate_deadlines_and_records_uncured_incidents():
    _, day, context = _context()
    client = next(iter(context.clients.values()))
    original_profile = context.policy.profiles[client.profile]
    equity = AllocationBand(target=Decimal("0.99"), lower=Decimal("0.95"), upper=Decimal("1"))
    forced = original_profile.model_copy(update={"equity": equity})
    profiles = dict(context.policy.profiles)
    profiles[client.profile] = forced
    policy = context.policy.model_copy(update={"profiles": profiles})
    forced_context = replace(context, policy=policy)
    tracker = BreachTracker()
    records = tracker.update(forced_context)
    assert any(item.rule_id == "RULE-07" for item in records)
    first = tracker.open_breaches[0]
    assert first.deadline_day == context.day + policy.global_policy.cure_window_days
    later_market = context.market.model_copy(update={
        "day": first.deadline_day,
        "conditions": context.market.conditions.model_copy(update={"day": first.deadline_day}),
    })
    overdue = replace(forced_context, day=first.deadline_day, market=later_market)
    tracker.update(overdue)
    assert tracker.incidents
    assert all(item.incident_recorded for item in tracker.open_breaches)
