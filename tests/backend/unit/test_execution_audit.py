from dataclasses import replace
from decimal import Decimal
import sqlite3
import shutil
import tempfile
from pathlib import Path

import pytest

from sentinel.audit_store import AuditStore
from sentinel.audit_cli import main as audit_cli_main
from sentinel.auditor import IndependentAuditor
from sentinel.compliance import ComplianceGate
from sentinel.compliance.types import DecisionOutcome, GateContext, TradeProposal
from sentinel.config import load_policy
from sentinel.ledger import Ledger
from sentinel.market import MarketSimulator
from sentinel.models import AllocationBand, CashBalance, Holding, Portfolio, Side
from sentinel.portfolio import PortfolioManager
from sentinel.signing import _create_authorized_order
from sentinel.simulation import SimulationEngine
from sentinel.synthetic import load_clients, load_instruments


TEST_SECRET = b"milestone-four-test-secret-32bytes!"


@pytest.fixture
def workspace_tmp_path():
    parent = Path(__file__).resolve().parents[3] / ".test-tmp"
    parent.mkdir(exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="m4-", dir=parent))
    try:
        yield path
    finally:
        shutil.rmtree(path)


def _execution_fixture(*, lot_size=None, cash_paise=None):
    instruments = list(load_instruments())
    selected_index = next(i for i, item in enumerate(instruments) if item.instrument_id == "I-016")
    if lot_size:
        instruments[selected_index] = instruments[selected_index].model_copy(update={"lot_size": lot_size})
    instruments = tuple(instruments)
    client = next(item for item in load_clients(seed=8) if item.client_id == "C-050")
    if cash_paise is not None:
        client = client.model_copy(update={"portfolio": client.portfolio.model_copy(update={
            "cash": CashBalance(amount_paise=cash_paise), "holdings": (), "version": 0,
        })})
    policy = load_policy()
    profiles = dict(policy.profiles)
    p5 = profiles[client.profile]
    bands = {
        "equity": AllocationBand(target=Decimal("0.05"), lower=Decimal("0"), upper=Decimal("1")),
        "debt": AllocationBand(target=Decimal("0.05"), lower=Decimal("0"), upper=Decimal("1")),
        "gold": AllocationBand(target=Decimal("0.05"), lower=Decimal("0"), upper=Decimal("1")),
        "cash_liquid": AllocationBand(target=Decimal("0.85"), lower=Decimal("0"), upper=Decimal("1")),
    }
    profiles[client.profile] = p5.model_copy(update={
        **bands, "issuer_cap": Decimal("1"), "instrument_cap": Decimal("1"),
        "sector_cap": Decimal("1"), "maximum_modified_duration_years": Decimal("100"),
        "minimum_five_day_liquidatable": Decimal("0"),
    })
    policy = policy.model_copy(update={"profiles": profiles})
    manager = PortfolioManager((client,), instruments, policy=policy)
    market = MarketSimulator(instruments, seed=8).advance_day(0)
    valuations = manager.value(market.prices_paise, 0, liquidity_multiplier=market.conditions.liquidity_multiplier)
    context = GateContext(
        clients={client.client_id: client}, portfolios={client.client_id: client.portfolio},
        valuations={item.client_id: item for item in valuations},
        instruments={item.instrument_id: item for item in instruments},
        market=market, policy=policy, day=0,
    )
    instrument = context.instruments["I-016"]
    mark = market.instruments[instrument.instrument_id]
    quantity = max(instrument.lot_size, (policy.global_policy.minimum_trade_paise // mark.price_paise + 1))
    quantity = ((quantity + instrument.lot_size - 1) // instrument.lot_size) * instrument.lot_size
    proposal = TradeProposal(
        proposal_id="TEST-BUY", order_id="ORDER-TEST-BUY", client_id=client.client_id,
        instrument_id=instrument.instrument_id, side=Side.BUY.value,
        quantity=quantity, proposed_price_paise=mark.price_paise,
        simulation_day=0, portfolio_version=client.portfolio.version,
    )
    return context, manager, proposal


def _authorize(context, proposal, gate=None):
    gate = gate or ComplianceGate(TEST_SECRET)
    decision = gate.evaluate(proposal, context)
    assert decision.outcome == DecisionOutcome.ACCEPTED, [(r.rule_id, r.explanation) for r in decision.rule_results if r.status.value == "FAIL"]
    return gate.authorize(decision, proposal)


def test_signed_buy_sell_accounting_and_version_advancement():
    context, manager, buy = _execution_fixture()
    gate = ComplianceGate(TEST_SECRET)
    order = _authorize(context, buy, gate)
    ledger = Ledger(TEST_SECRET)
    ledger.begin_day(context.market, context.policy.global_policy.daily_capacity_participation)
    result = ledger.execute(order, market=context.market, manager=manager, policy=context.policy)
    assert result.status == "EXECUTED"
    fill = result.fill
    assert fill is not None and fill.execution_price_paise > fill.reference_price_paise
    assert fill.fee_paise > 0 and fill.market_impact_rate > 0
    after_buy = manager.portfolio(buy.client_id)
    assert after_buy.version == 1 and after_buy.cash.amount_paise < context.portfolio(buy.client_id).cash.amount_paise
    assert next(row.quantity for row in after_buy.holdings if row.instrument_id == buy.instrument_id) == buy.quantity

    valuations = manager.value(context.market.prices_paise, 0, liquidity_multiplier=context.market.conditions.liquidity_multiplier)
    refreshed = replace(context,
        clients={client.client_id: client for client in manager.clients},
        portfolios={client.client_id: client.portfolio for client in manager.clients},
        valuations={item.client_id: item for item in valuations},
        seen_order_ids=frozenset(),
    )
    sell = buy.model_copy(update={
        "proposal_id": "TEST-SELL", "order_id": "ORDER-TEST-SELL", "side": Side.SELL.value,
        "portfolio_version": 1,
    })
    sell_order = _authorize(refreshed, sell, ComplianceGate(TEST_SECRET))
    result = ledger.execute(sell_order, market=context.market, manager=manager, policy=context.policy)
    assert result.status == "EXECUTED"
    assert manager.portfolio(buy.client_id).version == 2
    assert not manager.portfolio(buy.client_id).holdings
    assert result.fill.cash_delta_paise > 0


def test_invalid_modified_stale_duplicate_and_capacity_orders_do_not_mutate_state():
    context, manager, proposal = _execution_fixture()
    authorization = _authorize(context, proposal)
    ledger = Ledger(TEST_SECRET)
    ledger.begin_day(context.market, context.policy.global_policy.daily_capacity_participation)
    before = manager.portfolio(proposal.client_id)
    changed = authorization.model_copy(update={"quantity": authorization.quantity + 1})
    assert ledger.execute(changed, market=context.market, manager=manager, policy=context.policy).status == "REJECTED"
    assert manager.portfolio(proposal.client_id) == before
    bad_signature = authorization.model_copy(update={"signature": "0" * 64})
    assert ledger.execute(bad_signature, market=context.market, manager=manager, policy=context.policy).status == "REJECTED"
    assert manager.portfolio(proposal.client_id) == before
    assert ledger.execute(authorization, market=context.market, manager=manager, policy=context.policy).status == "EXECUTED"
    after = manager.portfolio(proposal.client_id)
    assert ledger.execute(authorization, market=context.market, manager=manager, policy=context.policy).status == "REJECTED"
    assert manager.portfolio(proposal.client_id) == after

    stale = _authorize(context, proposal.model_copy(update={"order_id": "ORDER-STALE", "proposal_id": "STALE"}))
    assert ledger.execute(stale, market=context.market, manager=manager, policy=context.policy).status == "REJECTED"
    assert manager.portfolio(proposal.client_id) == after

    too_large = proposal.model_copy(update={"order_id": "ORDER-CAP", "proposal_id": "CAP", "quantity": 10**9})
    cap_auth = _create_authorized_order(too_large, TEST_SECRET)
    assert ledger.execute(cap_auth, market=context.market, manager=manager, policy=context.policy).status == "REJECTED"
    assert manager.portfolio(proposal.client_id) == after


def test_cash_and_lot_failures_are_atomic():
    context, manager, proposal = _execution_fixture(cash_paise=0)
    large = _create_authorized_order(proposal, TEST_SECRET)
    ledger = Ledger(TEST_SECRET)
    ledger.begin_day(context.market, context.policy.global_policy.daily_capacity_participation)
    before = manager.portfolio(proposal.client_id)
    assert ledger.execute(large, market=context.market, manager=manager, policy=context.policy).status == "REJECTED"
    assert manager.portfolio(proposal.client_id) == before

    context, manager, proposal = _execution_fixture(lot_size=10)
    invalid_lot = _create_authorized_order(proposal.model_copy(update={"quantity": 1}), TEST_SECRET)
    ledger = Ledger(TEST_SECRET)
    ledger.begin_day(context.market, context.policy.global_policy.daily_capacity_participation)
    before = manager.portfolio(proposal.client_id)
    assert ledger.execute(invalid_lot, market=context.market, manager=manager, policy=context.policy).status == "REJECTED"
    assert manager.portfolio(proposal.client_id) == before


def test_simulation_evaluates_sequentially_executes_only_accepted_orders_and_audits():
    clients, instruments = load_clients(seed=9), load_instruments()
    client = next(item for item in clients if item.client_id == "C-050")
    engine = SimulationEngine(seed=9, clients=(client,), instruments=instruments, adversarial_mode=True)
    result = engine.run(days=1)
    day = result.final_day
    assert day is not None and day.fills
    assert result.audit_report is not None and result.audit_report.passed
    assert any(decision.outcome == DecisionOutcome.REJECTED and
               any(row.rule_id == "RULE-14" and row.status.value == "FAIL" for row in decision.rule_results)
               for decision in day.decisions)
    adversarial = [item for item in day.decisions if item.proposal_id.startswith("ADV-")]
    assert adversarial and all(item.outcome == DecisionOutcome.REJECTED for item in adversarial)
    assert all(item.status == "EXECUTED" for item in day.execution_attempts)
    assert day.clients[0].portfolio.version >= 1
    assert result.audit_report.chain.valid
    run_info = engine.audit_store.run_info(engine.run_id)
    assert run_info["status"] == "completed"
    assert run_info["completed_days"] == 1 and run_info["total_days"] == 1


def test_corrective_trade_resolves_hard_breach_through_gate_and_ledger():
    instruments = load_instruments()
    market0 = MarketSimulator(instruments, seed=12).advance_day(0)
    stock = next(item for item in instruments if item.instrument_id == "I-022")
    target_value = 40_000_000
    quantity = (target_value // market0.instruments[stock.instrument_id].price_paise // stock.lot_size) * stock.lot_size
    client = next(item for item in load_clients(seed=12) if item.client_id == "C-050")
    portfolio = Portfolio(
        client_id=client.client_id,
        cash=CashBalance(amount_paise=5_000_000_000 - quantity * market0.instruments[stock.instrument_id].price_paise),
        holdings=(Holding(instrument_id=stock.instrument_id, quantity=quantity),),
    )
    client = client.model_copy(update={"portfolio": portfolio})
    policy = load_policy()
    profiles = dict(policy.profiles)
    p5 = profiles[client.profile]
    profiles[client.profile] = p5.model_copy(update={
        "equity": AllocationBand(target=Decimal("0.05"), lower=Decimal("0"), upper=Decimal("0.20")),
        "debt": AllocationBand(target=Decimal("0.05"), lower=Decimal("0"), upper=Decimal("0.20")),
        "gold": AllocationBand(target=Decimal("0.05"), lower=Decimal("0"), upper=Decimal("0.20")),
        "cash_liquid": AllocationBand(target=Decimal("0.85"), lower=Decimal("0.60"), upper=Decimal("1")),
        "issuer_cap": Decimal("0.005"), "instrument_cap": Decimal("0.005"),
        "sector_cap": Decimal("0.50"), "minimum_five_day_liquidatable": Decimal("0"),
    })
    policy = policy.model_copy(update={"profiles": profiles})
    engine = SimulationEngine(seed=12, clients=(client,), instruments=instruments, policy=policy, events=())
    result = engine.run(days=6)
    day = result.final_day
    assert day is not None
    assert any(fill.side == Side.SELL for sim_day in result.days for fill in sim_day.fills)
    assert any(item.status == "RESOLVED" and item.rule_id in ("RULE-08", "RULE-09") for item in day.breaches)
    assert result.audit_report is not None and result.audit_report.passed


def test_uncured_breach_incident_is_persisted_and_audited():
    client = next(item for item in load_clients(seed=1) if item.client_id == "C-048")
    engine = SimulationEngine(seed=1, clients=(client,), instruments=load_instruments())
    result = engine.run(days=6)
    assert result.final_day is not None
    assert any(item.day == 5 for item in result.final_day.incidents)
    assert any(event["event_type"] == "BREACH_CLOSE" for event in engine.audit_store.events(engine.run_id))
    assert result.audit_report is not None and result.audit_report.passed


def test_hash_chain_detects_tampering_missing_and_reordered_rows(workspace_tmp_path):
    database = workspace_tmp_path / "audit.sqlite"
    store = AuditStore(database)
    store.create_run("r1", initial_clients=(), instruments=(), policy={}, scenario="baseline", seed=1)
    store.append_event("r1", "ONE", 0, {"value": 1})
    store.append_event("r1", "TWO", 0, {"value": 2})
    assert store.verify_chain("r1").valid
    copy_path, tampered = store.tamper_copy("r1", event_sequence=2)
    assert not tampered.valid and tampered.first_invalid_sequence == 2
    assert store.verify_chain("r1").valid  # the original was never modified

    connection = sqlite3.connect(database)
    connection.execute("DELETE FROM events WHERE run_id='r1' AND sequence=2")
    connection.commit()
    connection.close()
    missing = store.verify_chain("r1")
    assert not missing.valid
    store.close()

    reordered_db = workspace_tmp_path / "reordered.sqlite"
    reordered = AuditStore(reordered_db)
    reordered.create_run("r2", initial_clients=(), instruments=(), policy={}, scenario="baseline", seed=2)
    reordered.append_event("r2", "ONE", 0, {})
    reordered.append_event("r2", "TWO", 0, {})
    connection = sqlite3.connect(reordered_db)
    connection.execute("UPDATE events SET sequence=sequence+10 WHERE run_id='r2' AND sequence=2")
    connection.commit()
    connection.close()
    assert not reordered.verify_chain("r2").valid
    reordered.close()


def test_independent_auditor_detects_live_portfolio_mismatch(workspace_tmp_path):
    clients = load_clients(seed=9)
    client = next(item for item in clients if item.client_id == "C-050")
    engine = SimulationEngine(seed=9, clients=(client,), instruments=load_instruments(), audit_path=workspace_tmp_path / "audit-live.sqlite")
    result = engine.run(days=1)
    assert result.audit_report is not None and result.audit_report.passed
    changed = engine.portfolios.clients[0].model_copy(update={
        "portfolio": engine.portfolios.clients[0].portfolio.model_copy(update={
            "cash": CashBalance(amount_paise=engine.portfolios.clients[0].portfolio.cash.amount_paise + 1),
        }),
    })
    mismatch = IndependentAuditor().audit(engine.audit_store, engine.run_id,
        signing_secret=engine._run_secret, expected_clients=(changed,))
    assert not mismatch.passed
    assert any("cash mismatch" in finding for finding in mismatch.findings)
    engine.audit_store.close()


def test_safe_tamper_demonstration_changes_only_database_copy(workspace_tmp_path):
    db_path = workspace_tmp_path / "original.sqlite"
    client = next(item for item in load_clients(seed=9) if item.client_id == "C-050")
    engine = SimulationEngine(seed=9, clients=(client,), instruments=load_instruments(), audit_path=db_path)
    result = engine.run(days=1)
    assert result.audit_report and result.audit_report.passed
    assert audit_cli_main(["--database", str(db_path), "--run-id", engine.run_id]) == 0
    assert audit_cli_main(["--database", str(db_path), "--run-id", engine.run_id, "--tamper-copy"]) == 0
    copy_path, failed = engine.audit_store.tamper_copy(engine.run_id, event_sequence=1)
    assert copy_path != db_path and not failed.valid
    assert engine.audit_store.verify_chain(engine.run_id).valid
    engine.audit_store.close()
