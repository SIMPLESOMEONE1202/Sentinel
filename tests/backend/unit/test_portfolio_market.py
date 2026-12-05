from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from sentinel.calendar import SIMULATION_START, TRADING_DAYS, trading_calendar
from sentinel.config import load_policy
from sentinel.market import MarketScenario, MarketSimulator
from sentinel.models import CashBalance, Holding, Portfolio, Rating, SyntheticEvent
from sentinel.portfolio import PortfolioManager
from sentinel.simulation import SimulationEngine
from sentinel.synthetic import load_clients, load_event_configuration, load_instruments, load_synthetic_universe


def make_portfolio_manager(*, cash_paise=10_000, holdings=(), client_index=0, instruments=None):
    universe = tuple(instruments or load_instruments())
    clients = load_clients()
    original = clients[client_index]
    portfolio = Portfolio(
        client_id=original.client_id,
        cash=CashBalance(amount_paise=cash_paise),
        holdings=tuple(holdings),
    )
    client = original.model_copy(update={"portfolio": portfolio})
    return PortfolioManager((client,), universe), universe, client


def test_portfolio_initialization_preserves_fixture_cash_and_holdings():
    instruments, clients = load_synthetic_universe(seed=7)
    manager = PortfolioManager(clients, instruments)
    assert len(manager.clients) == 50
    assert manager.portfolio("C-041").cash.amount_paise == 6_000_000
    assert manager.portfolio("C-043").holdings[0].instrument_id == "I-019"
    assert manager.portfolio("C-043").holdings[0].quantity == 800


def test_transaction_free_valuation_calculates_nav_allocation_and_exposure():
    instruments = load_instruments()
    equity = next(item for item in instruments if item.instrument_id == "I-019")
    manager, _, client = make_portfolio_manager(
        cash_paise=10_000,
        holdings=(Holding(instrument_id=equity.instrument_id, quantity=3),),
    )
    prices = {item.instrument_id: 1_000 for item in instruments}
    prices[equity.instrument_id] = 2_000
    valuation = manager.value(prices, 0)[0]
    assert valuation.nav_paise == 16_000
    assert valuation.cash_paise == 10_000
    assert valuation.allocation_paise["equity"] == 6_000
    assert valuation.allocation_paise["cash_liquid"] == 10_000
    assert valuation.allocation_weights["equity"] == Decimal("0.37500000")
    assert valuation.instrument_exposure_weights[equity.instrument_id] == Decimal("0.37500000")
    assert valuation.issuer_exposure_paise[equity.issuer] == 6_000
    assert valuation.sector_exposure_paise[equity.sector] == 6_000
    assert manager.portfolio(client.client_id).holdings[0].quantity == 3


def test_five_day_liquidatability_uses_capacity_participation_lots_haircut_and_withdrawals():
    instruments = list(load_instruments())
    index = next(i for i, item in enumerate(instruments) if item.instrument_id == "I-019")
    instruments[index] = instruments[index].model_copy(update={
        "daily_capacity_paise": 1_000_000,
        "lot_size": 10,
        "liquidity_haircut_pct": Decimal("0.10"),
    })
    manager, instruments, client = make_portfolio_manager(
        cash_paise=10_000,
        holdings=(Holding(instrument_id="I-019", quantity=1_000),),
        instruments=instruments,
    )
    prices = {item.instrument_id: 1_000 for item in instruments}
    valuation = manager.value(
        prices,
        0,
        liquidity_multiplier=Decimal("0.2"),
        withdrawals_due_paise={client.client_id: 2_000},
    )[0]
    assert valuation.liquidatable_cash_paise == 8_000
    assert valuation.liquidatable_holdings_paise == 180_000
    assert valuation.liquidatable_five_day_paise == 188_000
    assert valuation.liquidatable_five_day_nav_ratio == Decimal("0.18613862")


def test_liquidity_participation_and_reserve_are_policy_configurable():
    instruments = list(load_instruments())
    index = next(i for i, item in enumerate(instruments) if item.instrument_id == "I-019")
    instruments[index] = instruments[index].model_copy(update={"daily_capacity_paise": 1_000_000,
                                                               "lot_size": 10,
                                                               "liquidity_haircut_pct": Decimal("0.10")})
    _, instruments, client = make_portfolio_manager(
        cash_paise=10_000,
        holdings=(Holding(instrument_id="I-019", quantity=1_000),),
        instruments=instruments,
    )
    default_policy = load_policy()
    custom_global = default_policy.global_policy.model_copy(update={
        "daily_capacity_participation": Decimal("0.10"),
        "liquidity_reserve_paise": 1_000,
    })
    manager = PortfolioManager((client,), instruments, default_policy.model_copy(update={"global_policy": custom_global}))
    prices = {item.instrument_id: 1_000 for item in instruments}
    valuation = manager.value(prices, 0, liquidity_multiplier=Decimal("0.2"))[0]
    assert valuation.liquidatable_cash_paise == 9_000
    assert valuation.liquidatable_holdings_paise == 90_000
    assert valuation.liquidatable_five_day_paise == 99_000


def test_deposits_withdrawals_and_underfunded_withdrawals_are_safe():
    manager, _, client = make_portfolio_manager(cash_paise=10_000)
    events = (
        SyntheticEvent(event_id="A-DEPOSIT", event_type="deposit", client_id=client.client_id,
                       day=0, amount_paise=2_000),
        SyntheticEvent(event_id="B-WITHDRAW", event_type="withdrawal", client_id=client.client_id,
                       day=0, amount_paise=15_000),
    )
    receipts = manager.apply_cash_flows(0, events)
    assert [(item.event_id, item.applied_paise, item.unpaid_paise) for item in receipts] == [
        ("A-DEPOSIT", 2_000, 0), ("B-WITHDRAW", 0, 15_000)
    ]
    assert manager.portfolio(client.client_id).cash.amount_paise == 12_000


def test_scheduled_flows_apply_on_configured_trading_day():
    all_clients = load_clients(seed=12)
    clients = tuple(client for client in all_clients if client.client_id in {"C-001", "C-046"})
    engine = SimulationEngine(seed=12, clients=clients)
    final = engine.run(days=21).final_day
    assert final is not None and final.day == 20
    flows = {(item.client_id, item.event_id): item for item in final.cash_flows}
    assert flows[("C-001", "CONTRIB-C-001")].applied_paise == 1_000_000
    assert flows[("C-046", "WITHDRAW-C046")].applied_paise == 2_500_000
    assert engine.portfolios.portfolio("C-001").cash.amount_paise > 1_000_000
    assert engine.portfolios.portfolio("C-046").cash.amount_paise >= 0
    assert engine.portfolios.future_withdrawals(10, engine.event_config)["C-046"] == 2_500_000


def test_large_configured_deposit_and_withdrawal_use_their_event_days():
    clients = tuple(client for client in load_clients() if client.client_id in {"C-046", "C-047"})
    events = tuple(SyntheticEvent.model_validate(row) for row in load_event_configuration()["events"])
    manager = PortfolioManager(clients, load_instruments())
    deposit = manager.apply_cash_flows(150, events)
    assert [(flow.client_id, flow.applied_paise) for flow in deposit] == [("C-047", 100_000_000)]
    withdrawal = manager.apply_cash_flows(400, events)
    large_withdrawal = next(flow for flow in withdrawal if flow.event_id == "WITHDRAW-C046-400")
    assert large_withdrawal.applied_paise == 50_000_000
    assert manager.portfolio("C-046").cash.amount_paise >= 0


def test_negative_cash_and_negative_holding_quantities_are_rejected():
    with pytest.raises(ValidationError):
        CashBalance(amount_paise=-1)
    with pytest.raises(ValidationError):
        Holding(instrument_id="I-001", quantity=-1)


def test_initial_holdings_must_be_in_lot_multiples():
    instruments = list(load_instruments())
    target_index = next(i for i, item in enumerate(instruments) if item.instrument_id == "I-019")
    instruments[target_index] = instruments[target_index].model_copy(update={"lot_size": 10})
    holding = Holding(instrument_id="I-019", quantity=3)
    with pytest.raises(ValueError, match="lot size"):
        make_portfolio_manager(holdings=(holding,), instruments=instruments)


def test_market_prices_and_conditions_update_each_day():
    instruments = load_instruments()
    market = MarketSimulator(instruments, seed=99)
    first = market.advance_day(0)
    second = market.advance_day(1)
    assert len(first.instruments) == 25
    assert set(first.prices_paise) == {item.instrument_id for item in instruments}
    assert first.conditions.day == 0
    assert first.prices_paise != second.prices_paise
    assert all(isinstance(value, int) and value > 0 for value in second.prices_paise.values())
    with pytest.raises(ValueError, match="sequentially"):
        market.advance_day(3)


def test_same_seed_repeats_and_different_seed_changes_market_results():
    instruments = load_instruments()
    a = MarketSimulator(instruments, seed=123)
    b = MarketSimulator(instruments, seed=123)
    c = MarketSimulator(instruments, seed=124)
    a_marks = [a.advance_day(day) for day in range(5)]
    b_marks = [b.advance_day(day) for day in range(5)]
    c_marks = [c.advance_day(day) for day in range(5)]
    assert [mark.model_dump() for mark in a_marks] == [mark.model_dump() for mark in b_marks]
    assert [mark.model_dump() for mark in a_marks] != [mark.model_dump() for mark in c_marks]


def test_all_seven_scenarios_have_observable_market_effects():
    instruments = load_instruments()
    market_runs = {}

    def at_day(scenario, target_day):
        scenario = MarketScenario(scenario)
        if scenario not in market_runs:
            market_runs[scenario] = {"simulator": MarketSimulator(instruments, scenario=scenario, seed=222), "days": []}
        run = market_runs[scenario]
        while len(run["days"]) <= target_day:
            run["days"].append(run["simulator"].advance_day(len(run["days"])))
        return run["days"][target_day]

    baseline_rate = at_day(MarketScenario.BASELINE, 199)
    rate_shock = at_day(MarketScenario.RATE_SHOCK, 199)
    assert rate_shock.conditions.interest_rate_bps - baseline_rate.conditions.interest_rate_bps == Decimal("150.0")
    baseline_pre_rate = at_day(MarketScenario.BASELINE, 179)
    shock_pre_rate = at_day(MarketScenario.RATE_SHOCK, 179)
    assert shock_pre_rate.conditions.interest_rate_bps == baseline_pre_rate.conditions.interest_rate_bps
    baseline_rate_start = at_day(MarketScenario.BASELINE, 180)
    shock_rate_start = at_day(MarketScenario.RATE_SHOCK, 180)
    assert shock_rate_start.conditions.interest_rate_bps - baseline_rate_start.conditions.interest_rate_bps == Decimal("7.5")
    debt_id = "I-003"
    assert rate_shock.prices_paise[debt_id] < baseline_rate.prices_paise[debt_id]

    baseline_equity = at_day(MarketScenario.BASELINE, 134)
    equity_crash = at_day(MarketScenario.EQUITY_CRASH, 134)
    equity_id = "I-019"
    relative_equity = Decimal(equity_crash.prices_paise[equity_id]) / Decimal(baseline_equity.prices_paise[equity_id])
    assert Decimal("0.68") < relative_equity < Decimal("0.80")
    assert equity_crash.conditions.volatility_index > baseline_equity.conditions.volatility_index
    assert equity_crash.conditions.correlation_index > baseline_equity.conditions.correlation_index

    credit_at_downgrade = at_day(MarketScenario.CREDIT_EVENT, 250)
    baseline_at_downgrade = at_day(MarketScenario.BASELINE, 250)
    aa_id = next(item.instrument_id for item in instruments if item.rating == Rating.AA)
    assert credit_at_downgrade.ratings[aa_id] == Rating.A_MINUS
    assert credit_at_downgrade.prices_paise[aa_id] < baseline_at_downgrade.prices_paise[aa_id]

    credit = at_day(MarketScenario.CREDIT_EVENT, 330)
    bbb_id = next(item.instrument_id for item in instruments if item.rating == Rating.BBB)
    assert credit.ratings[aa_id] == Rating.A_MINUS
    assert credit.ratings[bbb_id] == Rating.DEFAULT
    assert credit.prices_paise[bbb_id] < 50_000

    liquidity = at_day(MarketScenario.LIQUIDITY_CRUNCH, 200)
    liquidity_last = at_day(MarketScenario.LIQUIDITY_CRUNCH, 229)
    liquidity_after = at_day(MarketScenario.LIQUIDITY_CRUNCH, 230)
    assert liquidity.conditions.liquidity_multiplier == Decimal("0.2")
    assert liquidity_last.conditions.liquidity_multiplier == Decimal("0.2")
    assert liquidity_after.conditions.liquidity_multiplier > Decimal("0.2")
    assert all(mark.capacity_multiplier == Decimal("0.2") for mark in liquidity.instruments.values())

    restricted_before = at_day(MarketScenario.BASELINE, 179)
    restricted_on_day = at_day(MarketScenario.BASELINE, 180)
    assert "Aster Holdings" not in restricted_before.restricted_issuers
    assert "Aster Holdings" in restricted_on_day.restricted_issuers
    restricted = at_day(MarketScenario.RESTRICTED_LIST_SHOCK, 300)
    assert {"Alpha Finance", "Beta Finance", "Aster Holdings"}.issubset(restricted.restricted_issuers)

    combined = at_day(MarketScenario.COMBINED_STRESS, 330)
    assert combined.ratings[bbb_id] == Rating.DEFAULT
    assert {"Alpha Finance", "Beta Finance"}.issubset(combined.restricted_issuers)
    assert at_day(MarketScenario.COMBINED_STRESS, 200).conditions.liquidity_multiplier == Decimal("0.2")
    baseline_at_330 = at_day(MarketScenario.BASELINE, 330)
    assert combined.conditions.interest_rate_bps - baseline_at_330.conditions.interest_rate_bps == Decimal("150.0")
    assert combined.prices_paise[equity_id] < baseline_at_330.prices_paise[equity_id]
    credit_drop_ratio = Decimal(credit.prices_paise[bbb_id]) / Decimal(baseline_at_330.prices_paise[bbb_id])
    assert Decimal("0.39") < credit_drop_ratio < Decimal("0.41")


def test_client_profile_and_kyc_events_follow_day_indices():
    all_clients = load_clients(seed=7)
    clients = tuple(client for client in all_clients if client.client_id in {"C-044", "C-045"})
    engine = SimulationEngine(seed=7, clients=clients)
    result = engine.run(days=332)
    assert result.days[199].clients[0].profile.value == "P4"
    assert result.days[200].clients[0].profile.value == "P2"
    assert result.days[299].clients[1].kyc_valid is True
    assert all(result.days[day].clients[1].kyc_valid is False for day in range(300, 331))
    assert result.days[331].clients[1].kyc_valid is True
    assert "PROFILE-C044-200" in result.days[200].applied_client_event_ids


def test_504_trading_day_calendar_is_weekdays_from_configured_start():
    calendar = trading_calendar()
    assert len(calendar) == TRADING_DAYS == 504
    assert calendar[0] == SIMULATION_START == date(2027, 1, 4)
    assert all(day.weekday() < 5 for day in calendar)
    assert all((right - left).days in (1, 3) for left, right in zip(calendar, calendar[1:]))
    assert calendar[-1] == date(2028, 12, 7)


def test_simulation_determinism_across_full_day_state_updates():
    a = SimulationEngine(seed=321).run(days=5)
    b = SimulationEngine(seed=321).run(days=5)
    c = SimulationEngine(seed=322).run(days=5)
    assert [item.market.model_dump() for item in a.days] == [item.market.model_dump() for item in b.days]
    assert [item.portfolios for item in a.days] == [item.portfolios for item in b.days]
    assert [item.market.model_dump() for item in a.days] != [item.market.model_dump() for item in c.days]


def test_small_portfolio_can_complete_the_full_504_day_path():
    client = load_clients(seed=321)[0]
    result = SimulationEngine(seed=321, clients=(client,)).run()
    assert result.completed_days == 504
    assert result.days[0].day == 0
    assert result.days[-1].day == 503
    assert len(result.days[-1].portfolios) == 1


def test_zero_nav_account_keeps_zero_exposures_and_audits():
    original = load_clients(seed=321)[0]
    empty_portfolio = Portfolio(
        client_id=original.client_id,
        cash=CashBalance(amount_paise=0),
        holdings=(),
    )
    client = original.model_copy(update={"portfolio": empty_portfolio})
    result = SimulationEngine(seed=321, clients=(client,)).run(days=1)

    empty = result.days[0].portfolios[0]
    assert empty.nav_paise == 0
    assert empty.cash_paise == 0
    assert all(weight == 0 for weight in empty.allocation_weights.values())
    assert result.days[0].breaches
    assert result.audit_report is not None and result.audit_report.passed
