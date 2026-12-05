"""Sequential deterministic simulation orchestration through daily valuation."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
import hashlib
from typing import Iterable

from sentinel.calendar import TRADING_DAYS, trading_calendar
from sentinel.config import load_policy
from sentinel.agents import Analyst, Advisor, Rebalancer, RiskAssessment, RiskMonitor, StrategyTarget, Strategist
from sentinel.audit_store import AuditStore
from sentinel.auditor import AuditReport, IndependentAuditor
from sentinel.breaches import BreachIncident, BreachRecord, BreachTracker
from sentinel.compliance import ComplianceGate, DecisionRecord, TradeProposal
from sentinel.compliance.types import BreachCause, GateContext
from sentinel.compliance.types import FeeActivity, TradeActivity
from sentinel.ledger import ExecutionAttempt, ExecutionFill, Ledger
from sentinel.market import MarketScenario, MarketSimulator, MarketSnapshot
from sentinel.models import Client, Instrument, PolicyConfiguration, Side, SyntheticEvent
from sentinel.portfolio import CashFlowReceipt, PortfolioManager, PortfolioValuation
from sentinel.synthetic import load_event_configuration, load_synthetic_universe


@dataclass(frozen=True)
class SimulationDay:
    day: int
    calendar_date: date
    applied_client_event_ids: tuple[str, ...]
    cash_flows: tuple[CashFlowReceipt, ...]
    market: MarketSnapshot
    clients: tuple[Client, ...]
    portfolios: tuple[PortfolioValuation, ...]
    analyst_brief: object
    strategy_targets: tuple[StrategyTarget, ...]
    risk_assessments: tuple[RiskAssessment, ...]
    proposals: tuple[TradeProposal, ...]
    decisions: tuple[DecisionRecord, ...]
    breaches: tuple[BreachRecord, ...]
    incidents: tuple[BreachIncident, ...]
    execution_attempts: tuple[ExecutionAttempt, ...]
    fills: tuple[ExecutionFill, ...]
    audit_report: AuditReport | None


@dataclass(frozen=True)
class SimulationResult:
    scenario: MarketScenario
    seed: int
    days: tuple[SimulationDay, ...]
    audit_report: AuditReport | None = None

    @property
    def completed_days(self) -> int:
        return len(self.days)

    @property
    def final_day(self) -> SimulationDay | None:
        return self.days[-1] if self.days else None


class SimulationEngine:
    """Run common daily phases in order, stopping after market and valuation."""

    def __init__(
        self,
        *,
        scenario: MarketScenario | str = MarketScenario.BASELINE,
        seed: int = 20270104,
        clients: Iterable[Client] | None = None,
        instruments: Iterable[Instrument] | None = None,
        events: Iterable[SyntheticEvent] | None = None,
        policy: PolicyConfiguration | None = None,
        adversarial_mode: bool = False,
        audit_path: str = ":memory:",
        run_id: str | None = None,
    ) -> None:
        custom_clients = clients is not None
        if clients is None or instruments is None:
            default_instruments, default_clients = load_synthetic_universe(seed=seed)
            instruments = default_instruments if instruments is None else tuple(instruments)
            clients = default_clients if clients is None else tuple(clients)
        clients = tuple(clients)
        self.scenario = MarketScenario(scenario)
        self.seed = seed
        self.policy = policy or load_policy()
        self.adversarial_mode = adversarial_mode
        self.instruments = tuple(sorted(instruments, key=lambda item: item.instrument_id))
        event_config = tuple(events) if events is not None else tuple(
            SyntheticEvent.model_validate(row) for row in load_event_configuration()["events"]
        )
        if custom_clients and events is None:
            client_ids = {client.client_id for client in clients}
            event_config = tuple(event for event in event_config if event.client_id is None or event.client_id in client_ids)
        self.event_config = event_config
        self.portfolios = PortfolioManager(clients, self.instruments, policy=self.policy)
        self.market = MarketSimulator(
            self.instruments,
            scenario=self.scenario,
            seed=seed,
            events=self.event_config,
        )
        self.calendar = trading_calendar(TRADING_DAYS)
        self._next_day = 0
        self._history: list[SimulationDay] = []
        self.analyst = Analyst()
        self.strategist = Strategist()
        self.rebalancer = Rebalancer()
        self.risk_monitor = RiskMonitor()
        self.advisor = Advisor()
        self.breach_tracker = BreachTracker()
        self.run_id = run_id or f"run-{self.scenario.value}-{seed}"
        # Seed-derived only for this synthetic deterministic demo; agents never receive it.
        self._run_secret = hashlib.sha256(f"sentinel-v2-demo-run:{self.run_id}:{seed}".encode("utf-8")).digest()
        self.gate = ComplianceGate(self._run_secret)
        self._previous_market: MarketSnapshot | None = None
        self.audit_store = AuditStore(audit_path)
        self.audit_store.create_run(
            self.run_id, initial_clients=self.portfolios.clients, instruments=self.instruments,
            policy=self.policy, scenario=self.scenario.value, seed=seed,
            synthetic_events=self.event_config,
        )
        self.ledger = Ledger(self._run_secret, event_writer=lambda kind, event_day, payload:
                             self.audit_store.append_event(self.run_id, kind, event_day, payload))
        self._trade_history: list[TradeActivity] = []
        self._fee_history: list[FeeActivity] = []
        self._auditor = IndependentAuditor()

    def step(self) -> SimulationDay:
        """Run common daily phases through proposals and Gate decisions; never execute trades."""
        if self._next_day >= len(self.calendar):
            raise StopIteration("the 504-day simulation is complete")
        day = self._next_day

        # 1. Client profile, KYC, and review state changes.
        applied_client_event_ids = self.portfolios.apply_client_events(day, self.event_config)

        # 2. Scheduled deposits and withdrawals; underfunded withdrawals are recorded unpaid.
        cash_flows = self.portfolios.apply_cash_flows(day, self.event_config)

        # 3-4. Scenario and issuer events, prices/ratings, and daily capacity.
        market = self.market.advance_day(day)

        # 5. Transaction-free portfolio NAV and exposure valuation.
        future_withdrawals = self.portfolios.future_withdrawals(day, self.event_config)
        valuations = self.portfolios.value(
            market.prices_paise,
            day,
            liquidity_multiplier=market.conditions.liquidity_multiplier,
            withdrawals_due_paise=future_withdrawals,
        )

        # Persist source events before proposal evaluation; the audit stream is chronological.
        self.audit_store.append_event(self.run_id, "CLIENT_DAY_STATE", day, {
            "applied_event_ids": applied_client_event_ids,
            "clients": {client.client_id: {
                "profile": client.profile, "account_status": client.account_status,
                "kyc_valid": client.kyc_valid, "profile_review_due_day": client.profile_review_due_day,
            } for client in self.portfolios.clients},
        })
        for receipt in cash_flows:
            self.audit_store.append_event(self.run_id, "CASH_FLOW", day, receipt)
        self.audit_store.append_event(self.run_id, "MARKET_SNAPSHOT", day, {
            "scenario": market.scenario.value,
            "conditions": market.conditions,
            "restricted_issuers": market.restricted_issuers,
            "instruments": {iid: {
                **mark.model_dump(mode="json"), "rating": market.ratings[iid].value,
            } for iid, mark in sorted(market.instruments.items())},
        })

        # 6. Passive breach scan and risk-zone classification from marked state.
        context = GateContext(
            clients={client.client_id: client for client in self.portfolios.clients},
            portfolios={client.client_id: client.portfolio for client in self.portfolios.clients},
            valuations={item.client_id: item for item in valuations},
            instruments={item.instrument_id: item for item in self.instruments},
            market=market,
            policy=self.policy,
            day=day,
            withdrawals_due_paise=future_withdrawals,
            active_breaches=self.breach_tracker.active_refs(),
            seen_order_ids=self.gate.seen_order_ids,
        )
        causes = {}
        if cash_flows:
            causes.update({receipt.client_id: BreachCause.CASH_FLOW for receipt in cash_flows})
        if applied_client_event_ids:
            event_clients = {event.client_id for event in self.event_config
                             if event.event_id in applied_client_event_ids and event.client_id}
            causes.update({client_id: BreachCause.RATING_OR_RESTRICTION for client_id in event_clients})
        breaches = self.breach_tracker.update(context, cause_by_client=causes)
        context = replace(context, active_breaches=self.breach_tracker.active_refs())
        self.audit_store.append_event(self.run_id, "BREACH_SCAN", day, {
            "breaches": breaches, "incidents": self.breach_tracker.incidents,
        })
        risk_assessments = self.risk_monitor.assess(
            self.portfolios.clients, valuations, self.policy.profiles, breaches,
            amber_rebalance_distance=self.policy.global_policy.amber_rebalance_distance,
        )

        # 7. Produce deterministic, propose-only agent outputs.
        analyst_brief = self.analyst.analyze(market, self._previous_market, self.instruments)
        targets = self.strategist.target_for(self.portfolios.clients, self.instruments, market, self.policy.profiles)
        corrections = self.risk_monitor.propose_corrections(
            self.portfolios.clients, valuations, self.instruments, market, targets,
            self.breach_tracker.open_breaches, day=day, policy=self.policy,
        )
        rebalancer_proposals = self.rebalancer.propose(
            self.portfolios.clients, valuations, self.instruments, market, targets,
            policy=self.policy, withdrawals_due_paise=future_withdrawals, day=day,
        )
        proposals = tuple(sorted((*corrections, *rebalancer_proposals),
                                 key=lambda item: (0 if item.side == "SELL" else 1, item.client_id, item.proposal_id)))
        if self.adversarial_mode:
            proposals += self.advisor.adversarial_proposals(context)
        for proposal in proposals:
            self.audit_store.append_event(self.run_id, "AGENT_PROPOSAL", day, proposal)

        self.ledger.begin_day(market, self.policy.global_policy.daily_capacity_participation)
        decisions: list[DecisionRecord] = []
        attempts: list[ExecutionAttempt] = []
        self._executed_today_start = len(self.ledger.fills)
        self._attempts_today_start = len(self.ledger.attempts)
        ordered_proposals = sorted(proposals, key=lambda item: (item.client_id, item.proposal_id))
        for proposal in ordered_proposals:
            current_clients = self.portfolios.clients
            current_valuations = self.portfolios.value(
                market.prices_paise, day,
                liquidity_multiplier=market.conditions.liquidity_multiplier,
                withdrawals_due_paise=future_withdrawals,
            )
            current_context = replace(
                context,
                clients={client.client_id: client for client in current_clients},
                portfolios={client.client_id: client.portfolio for client in current_clients},
                valuations={item.client_id: item for item in current_valuations},
                active_breaches=self.breach_tracker.active_refs(),
                remaining_capacity_paise=self.ledger.remaining_capacity_paise,
                trade_history=tuple(self._trade_history),
                fee_history=tuple(self._fee_history),
                seen_order_ids=self.gate.seen_order_ids,
            )
            decision = self.gate.evaluate(proposal, current_context)
            decisions.append(decision)
            self.audit_store.append_event(self.run_id, "GATE_DECISION", day, decision)
            if decision.outcome.value != "ACCEPTED":
                continue
            authorization = self.gate.authorize(decision, proposal)
            self.audit_store.append_event(self.run_id, "SIGNED_ORDER", day, authorization)
            attempt = self.ledger.execute(authorization, market=market, manager=self.portfolios, policy=self.policy)
            attempts.append(attempt)
            if attempt.fill is not None:
                self._trade_history.append(TradeActivity(
                    client_id=proposal.client_id, instrument_id=proposal.instrument_id,
                    side=Side(proposal.side), day=day, fee_paise=attempt.fill.fee_paise,
                ))
                current_nav = current_context.valuation(proposal.client_id)
                self._fee_history.append(FeeActivity(day=day, fee_paise=attempt.fill.fee_paise,
                                                     nav_paise=current_nav.nav_paise if current_nav else 0))
                after_fill_clients = self.portfolios.clients
                after_fill_values = self.portfolios.value(
                    market.prices_paise, day,
                    liquidity_multiplier=market.conditions.liquidity_multiplier,
                    withdrawals_due_paise=future_withdrawals,
                )
                after_fill_context = replace(
                    context,
                    clients={client.client_id: client for client in after_fill_clients},
                    portfolios={client.client_id: client.portfolio for client in after_fill_clients},
                    valuations={item.client_id: item for item in after_fill_values},
                    active_breaches=self.breach_tracker.active_refs(),
                    remaining_capacity_paise=self.ledger.remaining_capacity_paise,
                    trade_history=tuple(self._trade_history),
                    fee_history=tuple(self._fee_history),
                    seen_order_ids=self.gate.seen_order_ids,
                )
                self.breach_tracker.update(after_fill_context, resolution_source_by_client={
                    attempt.fill.client_id: attempt.fill.order_id,
                })
                self.audit_store.append_event(self.run_id, "BREACH_AFTER_FILL", day, {
                    "records": self.breach_tracker.records, "incidents": self.breach_tracker.incidents,
                })
        for attempt in attempts:
            self.audit_store.append_event(self.run_id, "EXECUTION_ATTEMPT", day, attempt)

        # 10. Close on post-trade marks, resolve cures, persist a final source snapshot, audit replay.
        final_valuations = self.portfolios.value(
            market.prices_paise, day,
            liquidity_multiplier=market.conditions.liquidity_multiplier,
            withdrawals_due_paise=future_withdrawals,
        )
        close_context = replace(
            context,
            clients={client.client_id: client for client in self.portfolios.clients},
            portfolios={client.client_id: client.portfolio for client in self.portfolios.clients},
            valuations={item.client_id: item for item in final_valuations},
            active_breaches=self.breach_tracker.active_refs(),
        )
        breaches = self.breach_tracker.update(close_context, resolution_source_by_client={
            fill.client_id: fill.order_id for fill in self.ledger.fills[self._executed_today_start:]
        })
        self.audit_store.append_event(self.run_id, "BREACH_CLOSE", day, {
            "records": self.breach_tracker.records, "incidents": self.breach_tracker.incidents,
        })
        risk_assessments = self.risk_monitor.assess(
            self.portfolios.clients, final_valuations, self.policy.profiles, breaches,
            amber_rebalance_distance=self.policy.global_policy.amber_rebalance_distance,
        )
        state_payload = {
            "day": day,
            "calendar_date": self.calendar[day].isoformat(),
            "portfolios": {client.client_id: {
                "cash": client.portfolio.cash.amount_paise,
                "holdings": {holding.instrument_id: holding.quantity for holding in client.portfolio.holdings},
                "version": client.portfolio.version,
            } for client in self.portfolios.clients},
            "nav_paise": {item.client_id: item.nav_paise for item in final_valuations},
            "valuations": {item.client_id: item.model_dump(mode="json") for item in final_valuations},
            "cumulative_fees_paise": sum(fill.fee_paise for fill in self.ledger.fills),
            "clients": {client.client_id: {
                "name": client.name,
                "profile": client.profile.value, "account_status": client.account_status.value,
                "kyc_valid": client.kyc_valid,
                "profile_review_due_day": client.profile_review_due_day,
                "excluded_sectors": client.excluded_sectors,
                "excluded_issuers": client.excluded_issuers,
                "excluded_instruments": client.excluded_instruments,
            } for client in self.portfolios.clients},
            "open_breaches": [item.model_dump(mode="json") for item in self.breach_tracker.open_breaches],
            "risk_assessments": risk_assessments,
            "withdrawals_due_paise": future_withdrawals,
            "liquidity_multiplier": market.conditions.liquidity_multiplier,
        }
        self.audit_store.append_event(self.run_id, "DAILY_CLOSE", day, state_payload)
        self._previous_market = market

        result = SimulationDay(
            day=day,
            calendar_date=self.calendar[day],
            applied_client_event_ids=applied_client_event_ids,
            cash_flows=cash_flows,
            market=market,
            clients=self.portfolios.clients,
            portfolios=final_valuations,
            analyst_brief=analyst_brief,
            strategy_targets=targets,
            risk_assessments=risk_assessments,
            proposals=proposals,
            decisions=tuple(decisions),
            breaches=breaches,
            incidents=self.breach_tracker.incidents,
            execution_attempts=tuple(attempts),
            fills=self.ledger.fills[self._executed_today_start:],
            audit_report=None,
        )
        self._next_day += 1
        self._history.append(result)
        return result

    def run(self, days: int = TRADING_DAYS) -> SimulationResult:
        """Run up to `days` consecutive ticks, defaulting to the full 504-day horizon."""
        if days < 0 or days > TRADING_DAYS:
            raise ValueError(f"days must be between 0 and {TRADING_DAYS}")
        if days < self._next_day:
            raise ValueError("requested day count is before the current simulation position")
        if days > 0:
            self.audit_store.set_total_days(self.run_id, days)
        for _ in range(days - self._next_day):
            self.step()
        report = None
        if self._history:
            report = self._auditor.audit(
                self.audit_store, self.run_id, signing_secret=self._run_secret,
                expected_clients=self.portfolios.clients,
            )
            self.audit_store.append_event(self.run_id, "AUDIT_RESULT", self._history[-1].day, report)
            report = report.model_copy(update={"chain": self.audit_store.verify_chain(self.run_id)})
            self._history[-1] = replace(self._history[-1], audit_report=report)
        return SimulationResult(scenario=self.scenario, seed=self.seed, days=tuple(self._history), audit_report=report)
