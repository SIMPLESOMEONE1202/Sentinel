"""Portfolio state, cash-flow processing, and transaction-free valuation."""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Iterable

from pydantic import BaseModel, ConfigDict, Field

from sentinel.calendar import TRADING_DAYS
from sentinel.models import (
    AccountStatus,
    AssetClass,
    CashBalance,
    Client,
    Holding,
    Instrument,
    Portfolio,
    ProfileId,
    PolicyConfiguration,
    SyntheticEvent,
    SyntheticEventType,
)
from sentinel.synthetic import validate_client_holdings
from sentinel.config import load_policy

RATIO_PLACES = Decimal("0.00000001")


class CashFlowReceipt(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str
    client_id: str
    day: int = Field(ge=0)
    direction: str
    requested_paise: int = Field(ge=0)
    applied_paise: int = Field(ge=0)
    unpaid_paise: int = Field(ge=0)


class HoldingValuation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    instrument_id: str
    quantity: int = Field(ge=0)
    price_paise: int = Field(gt=0)
    market_value_paise: int = Field(ge=0)
    nav_weight: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))


class PortfolioValuation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    client_id: str
    profile: ProfileId
    account_status: AccountStatus
    kyc_valid: bool
    profile_review_due_day: int = Field(ge=0)
    day: int = Field(ge=0)
    cash_paise: int = Field(ge=0)
    nav_paise: int = Field(ge=0)
    holdings: tuple[HoldingValuation, ...]
    allocation_paise: dict[str, int]
    allocation_weights: dict[str, Decimal]
    issuer_exposure_paise: dict[str, int]
    issuer_exposure_weights: dict[str, Decimal]
    instrument_exposure_paise: dict[str, int]
    instrument_exposure_weights: dict[str, Decimal]
    sector_exposure_paise: dict[str, int]
    sector_exposure_weights: dict[str, Decimal]
    liquidatable_cash_paise: int = Field(ge=0)
    liquidatable_holdings_paise: int = Field(ge=0)
    liquidatable_five_day_paise: int = Field(ge=0)
    liquidatable_five_day_nav_ratio: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    portfolio_version: int = Field(ge=0)


class PortfolioManager:
    """Own current client and portfolio state without trade or ledger behavior."""

    def __init__(
        self,
        clients: Iterable[Client],
        instruments: Iterable[Instrument],
        policy: PolicyConfiguration | None = None,
    ):
        ordered_clients = tuple(sorted(clients, key=lambda item: item.client_id))
        ordered_instruments = tuple(sorted(instruments, key=lambda item: item.instrument_id))
        if len({client.client_id for client in ordered_clients}) != len(ordered_clients):
            raise ValueError("client IDs must be unique")
        if len({instrument.instrument_id for instrument in ordered_instruments}) != len(ordered_instruments):
            raise ValueError("instrument IDs must be unique")
        validate_client_holdings(ordered_clients, ordered_instruments)
        self._clients = {client.client_id: client for client in ordered_clients}
        self._instruments = {instrument.instrument_id: instrument for instrument in ordered_instruments}
        self.policy = policy or load_policy()

    @property
    def clients(self) -> tuple[Client, ...]:
        return tuple(self._clients[key] for key in sorted(self._clients))

    @property
    def instruments(self) -> tuple[Instrument, ...]:
        return tuple(self._instruments[key] for key in sorted(self._instruments))

    def client(self, client_id: str) -> Client:
        return self._clients[client_id]

    def portfolio(self, client_id: str) -> Portfolio:
        return self._clients[client_id].portfolio

    def _commit_ledger_portfolio(self, client_id: str, expected_version: int, portfolio: Portfolio) -> None:
        """Single-writer hook used by the execution ledger after all checks succeed."""
        client = self._clients.get(client_id)
        if client is None or client.portfolio.version != expected_version:
            raise ValueError("portfolio changed before ledger commit")
        if portfolio.client_id != client_id or portfolio.version != expected_version + 1:
            raise ValueError("ledger portfolio must belong to the client and advance one version")
        self._clients[client_id] = client.model_copy(update={"portfolio": portfolio})

    def apply_client_events(
        self, day: int, events: Iterable[SyntheticEvent]
    ) -> tuple[str, ...]:
        """Apply profile/KYC/review events in stable event-ID order."""
        applied: list[str] = []
        for event in sorted(events, key=lambda item: item.event_id):
            client_id = event.client_id
            if client_id is None:
                continue
            client = self._clients.get(client_id)
            if client is None:
                raise ValueError(f"event {event.event_id} references unknown client {client_id}")
            if event.event_type == SyntheticEventType.PROFILE_CHANGE and event.day == day:
                client = client.model_copy(update={"profile": event.profile})
            elif event.event_type == SyntheticEventType.KYC_CHANGE and event.day == day:
                client = client.model_copy(update={"kyc_valid": event.valid})
            elif event.event_type == SyntheticEventType.PROFILE_REVIEW_DUE and event.due_day == day:
                client = client.model_copy(update={"profile_review_due_day": event.due_day})
            else:
                continue
            self._clients[client_id] = client
            applied.append(event.event_id)
        return tuple(applied)

    def apply_cash_flows(
        self, day: int, events: Iterable[SyntheticEvent]
    ) -> tuple[CashFlowReceipt, ...]:
        """Apply configured flows; an underfunded withdrawal is rejected in full."""
        due: list[tuple[str, SyntheticEvent, int, str]] = []
        for event in events:
            if event.event_type in (SyntheticEventType.DEPOSIT, SyntheticEventType.WITHDRAWAL):
                if event.day == day:
                    due.append((event.client_id or "", event, event.amount_paise or 0, event.event_type.value))
            elif event.event_type in (
                SyntheticEventType.DEPOSIT_SCHEDULE,
                SyntheticEventType.WITHDRAWAL_SCHEDULE,
            ):
                assert event.first_day is not None and event.last_day is not None
                assert event.interval_days is not None and event.amount_paise is not None
                if event.first_day <= day <= event.last_day and (day - event.first_day) % event.interval_days == 0:
                    direction = "deposit" if event.event_type == SyntheticEventType.DEPOSIT_SCHEDULE else "withdrawal"
                    due.append((event.client_id or "", event, event.amount_paise, direction))

        receipts: list[CashFlowReceipt] = []
        for client_id, event, amount, direction in sorted(due, key=lambda row: (row[0], row[1].event_id)):
            if client_id not in self._clients:
                raise ValueError(f"cash-flow event {event.event_id} references unknown client {client_id}")
            client = self._clients[client_id]
            current_cash = client.portfolio.cash.amount_paise
            if direction == "deposit":
                applied, unpaid = amount, 0
                new_cash = current_cash + applied
            else:
                applied = amount if current_cash >= amount else 0
                unpaid = amount - applied
                new_cash = current_cash - applied
            updated_portfolio = Portfolio(
                client_id=client_id,
                cash=CashBalance(amount_paise=new_cash),
                holdings=client.portfolio.holdings,
                version=client.portfolio.version + (1 if applied else 0),
            )
            self._clients[client_id] = client.model_copy(update={"portfolio": updated_portfolio})
            receipts.append(CashFlowReceipt(
                event_id=event.event_id,
                client_id=client_id,
                day=day,
                direction=direction,
                requested_paise=amount,
                applied_paise=applied,
                unpaid_paise=unpaid,
            ))
        return tuple(receipts)

    def value(
        self,
        prices_paise: dict[str, int],
        day: int,
        *,
        liquidity_multiplier: Decimal = Decimal("1"),
        withdrawals_due_paise: dict[str, int] | None = None,
    ) -> tuple[PortfolioValuation, ...]:
        """Mark the current portfolios at supplied integer-paise prices without transactions."""
        if set(prices_paise) != set(self._instruments):
            missing = sorted(set(self._instruments) - set(prices_paise))
            unknown = sorted(set(prices_paise) - set(self._instruments))
            raise ValueError(f"price universe mismatch; missing={missing}, unknown={unknown}")
        if any(not isinstance(price, int) or price <= 0 for price in prices_paise.values()):
            raise ValueError("all market prices must be positive integer paise")

        valuations: list[PortfolioValuation] = []
        withdrawals_due_paise = withdrawals_due_paise or {}
        for client in self.clients:
            cash = client.portfolio.cash.amount_paise
            holdings: list[HoldingValuation] = []
            nav = cash
            allocation = {"equity": 0, "debt": 0, "gold": 0, "cash_liquid": cash}
            issuer_values: dict[str, int] = {}
            instrument_values: dict[str, int] = {}
            sector_values: dict[str, int] = {}
            for holding in sorted(client.portfolio.holdings, key=lambda item: item.instrument_id):
                instrument = self._instruments[holding.instrument_id]
                price = prices_paise[holding.instrument_id]
                value = holding.quantity * price
                nav += value
                if instrument.asset_class == AssetClass.EQUITY:
                    allocation["equity"] += value
                elif instrument.asset_class in (AssetClass.DEBT, AssetClass.DIVERSIFIED_DEBT):
                    allocation["debt"] += value
                elif instrument.asset_class == AssetClass.GOLD:
                    allocation["gold"] += value
                else:
                    allocation["cash_liquid"] += value
                issuer_values[instrument.issuer] = issuer_values.get(instrument.issuer, 0) + value
                instrument_values[instrument.instrument_id] = value
                if instrument.sector and instrument.asset_class == AssetClass.EQUITY and not instrument.diversified:
                    sector_values[instrument.sector] = sector_values.get(instrument.sector, 0) + value
                holdings.append(HoldingValuation(
                    instrument_id=instrument.instrument_id,
                    quantity=holding.quantity,
                    price_paise=price,
                    market_value_paise=value,
                    nav_weight=self._weight(value, nav) if nav else Decimal("0"),
                ))
            # Compute weights only after NAV includes every holding.
            holdings = [item.model_copy(update={"nav_weight": self._weight(item.market_value_paise, nav) if nav else Decimal("0")}) for item in holdings]
            available_cash = max(
                cash - self.policy.global_policy.liquidity_reserve_paise - withdrawals_due_paise.get(client.client_id, 0),
                0,
            )
            liquidatable_holdings = 0
            participation = self.policy.global_policy.daily_capacity_participation
            for holding in client.portfolio.holdings:
                instrument = self._instruments[holding.instrument_id]
                price = prices_paise[holding.instrument_id]
                per_unit_budget = (
                    Decimal(5)
                    * Decimal(instrument.daily_capacity_paise)
                    * liquidity_multiplier
                    * participation
                    / Decimal(price)
                )
                lots = (per_unit_budget / Decimal(instrument.lot_size)).to_integral_value(rounding=ROUND_FLOOR)
                sellable_units = min(holding.quantity, int(lots) * instrument.lot_size)
                net_value = Decimal(sellable_units * price) * (Decimal(1) - instrument.liquidity_haircut_pct)
                liquidatable_holdings += int(net_value.to_integral_value(rounding=ROUND_FLOOR))
            liquidatable_total = min(nav, available_cash + liquidatable_holdings)
            valuations.append(PortfolioValuation(
                client_id=client.client_id,
                profile=client.profile,
                account_status=client.account_status,
                kyc_valid=client.kyc_valid,
                profile_review_due_day=client.profile_review_due_day,
                day=day,
                cash_paise=cash,
                nav_paise=nav,
                holdings=tuple(holdings),
                allocation_paise=allocation,
                allocation_weights={key: self._weight(value, nav) if nav else Decimal("0") for key, value in allocation.items()},
                issuer_exposure_paise=issuer_values,
                issuer_exposure_weights={key: self._weight(value, nav) if nav else Decimal("0") for key, value in issuer_values.items()},
                instrument_exposure_paise=instrument_values,
                instrument_exposure_weights={key: self._weight(value, nav) if nav else Decimal("0") for key, value in instrument_values.items()},
                sector_exposure_paise=sector_values,
                sector_exposure_weights={key: self._weight(value, nav) if nav else Decimal("0") for key, value in sector_values.items()},
                liquidatable_cash_paise=available_cash,
                liquidatable_holdings_paise=liquidatable_holdings,
                liquidatable_five_day_paise=liquidatable_total,
                liquidatable_five_day_nav_ratio=self._weight(liquidatable_total, nav) if nav else Decimal("0"),
                portfolio_version=client.portfolio.version,
            ))
        return tuple(valuations)

    def future_withdrawals(self, day: int, events: Iterable[SyntheticEvent], horizon_days: int = 10) -> dict[str, int]:
        """Sum configured withdrawals on the next `horizon_days` trading indices."""
        last_day = min(TRADING_DAYS - 1, day + horizon_days)
        totals: dict[str, int] = {}
        for event in events:
            if event.event_type == SyntheticEventType.WITHDRAWAL and event.day is not None:
                due_days = (event.day,) if day < event.day <= last_day else ()
            elif event.event_type == SyntheticEventType.WITHDRAWAL_SCHEDULE:
                assert event.first_day is not None and event.last_day is not None and event.interval_days is not None
                first_due = max(day + 1, event.first_day)
                due_days = tuple(
                    due for due in range(first_due, min(last_day, event.last_day) + 1)
                    if (due - event.first_day) % event.interval_days == 0
                )
            else:
                continue
            totals[event.client_id or ""] = totals.get(event.client_id or "", 0) + len(due_days) * (event.amount_paise or 0)
        return totals

    @staticmethod
    def _weight(value_paise: int, nav_paise: int) -> Decimal:
        return (Decimal(value_paise) / Decimal(nav_paise)).quantize(RATIO_PLACES, rounding=ROUND_CEILING)
