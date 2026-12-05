"""Single-writer, integer-paise execution ledger for Gate-authorized orders."""

from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR
from typing import Callable

from pydantic import Field

from sentinel.models import CashBalance, DomainModel, Holding, Portfolio, Side
from sentinel.portfolio import PortfolioManager
from sentinel.execution_costs import execution_terms
from sentinel.signing import AuthorizedOrder, verify_authorized_order


class ExecutionFill(DomainModel):
    order_id: str
    proposal_id: str
    client_id: str
    instrument_id: str
    side: Side
    quantity: int = Field(gt=0)
    reference_price_paise: int = Field(gt=0)
    execution_price_paise: int = Field(gt=0)
    gross_notional_paise: int = Field(gt=0)
    fee_paise: int = Field(ge=0)
    spread_rate: Decimal
    market_impact_rate: Decimal
    cash_delta_paise: int
    portfolio_version_before: int = Field(ge=0)
    portfolio_version_after: int = Field(ge=1)
    simulation_day: int = Field(ge=0)
    authorization: AuthorizedOrder


class ExecutionAttempt(DomainModel):
    order_id: str
    proposal_id: str
    simulation_day: int = Field(ge=0)
    status: str
    explanation: str
    fill: ExecutionFill | None = None


class Ledger:
    """Executes authorized orders sequentially and commits only complete fills."""

    def __init__(self, signing_secret: bytes, *, event_writer: Callable[[str, int, dict], object] | None = None):
        self.__signing_secret = signing_secret
        self._event_writer = event_writer
        self._executed_order_ids: set[str] = set()
        self._remaining_capacity: dict[str, int] = {}
        self._attempts: list[ExecutionAttempt] = []
        self._fills: list[ExecutionFill] = []

    @property
    def attempts(self) -> tuple[ExecutionAttempt, ...]:
        return tuple(self._attempts)

    @property
    def fills(self) -> tuple[ExecutionFill, ...]:
        return tuple(self._fills)

    @property
    def remaining_capacity_paise(self) -> dict[str, int]:
        return dict(self._remaining_capacity)

    def begin_day(self, market, participation: Decimal = Decimal("1")) -> None:
        self._remaining_capacity = {
            key: int((Decimal(item.daily_capacity_paise) * participation).to_integral_value(rounding=ROUND_FLOOR))
            for key, item in sorted(market.instruments.items())
        }

    def execute(self, order: AuthorizedOrder, *, market, manager: PortfolioManager, policy) -> ExecutionAttempt:
        """Recheck authorization and every ledger invariant before committing a fill."""
        try:
            fill, next_portfolio = self._prepare_fill(order, market=market, manager=manager, policy=policy)
        except Exception as exc:
            attempt = ExecutionAttempt(
                order_id=order.order_id,
                proposal_id=order.proposal_id,
                simulation_day=order.simulation_day,
                status="REJECTED",
                explanation=f"Execution rejected: {type(exc).__name__}: {exc}",
            )
            self._record_attempt(attempt)
            return attempt

        # Persist the complete event before the simple in-memory reference swap. All validation
        # and arithmetic has completed, so this commit boundary cannot partially update state.
        if self._event_writer:
            self._event_writer("FILL", fill.simulation_day, fill.model_dump(mode="json"))
        manager._commit_ledger_portfolio(order.client_id, fill.portfolio_version_before, next_portfolio)
        self._remaining_capacity[order.instrument_id] -= fill.quantity * fill.reference_price_paise
        self._executed_order_ids.add(order.order_id)
        self._fills.append(fill)
        attempt = ExecutionAttempt(
            order_id=order.order_id, proposal_id=order.proposal_id,
            simulation_day=order.simulation_day, status="EXECUTED",
            explanation="Signed order passed ledger checks and was filled atomically.", fill=fill,
        )
        self._attempts.append(attempt)
        return attempt

    def _prepare_fill(self, order: AuthorizedOrder, *, market, manager: PortfolioManager, policy):
        if not verify_authorized_order(order, self.__signing_secret):
            raise ValueError("invalid signature or modified authorized order")
        if order.order_id in self._executed_order_ids:
            raise ValueError("duplicate order ID")
        if order.simulation_day != market.day:
            raise ValueError("order is stale for the current simulation day")
        client = next((item for item in manager.clients if item.client_id == order.client_id), None)
        if client is None:
            raise ValueError("unknown client")
        portfolio = client.portfolio
        if portfolio.version != order.portfolio_version:
            raise ValueError(f"stale portfolio version; order={order.portfolio_version}, current={portfolio.version}")
        instrument = next((item for item in manager.instruments if item.instrument_id == order.instrument_id), None)
        mark = market.instruments.get(order.instrument_id)
        if instrument is None or mark is None:
            raise ValueError("unknown instrument or missing market mark")
        if order.quantity <= 0 or order.quantity % instrument.lot_size:
            raise ValueError("quantity must be positive and a multiple of instrument lot size")
        reference_notional = order.quantity * mark.price_paise
        if reference_notional > self._remaining_capacity.get(order.instrument_id, mark.daily_capacity_paise):
            raise ValueError("remaining daily instrument capacity exceeded")
        held = next((item.quantity for item in portfolio.holdings if item.instrument_id == order.instrument_id), 0)
        spread_rate = instrument.spread_rate
        if order.side == Side.BUY:
            execution_price, gross, fee, cash_delta, impact_rate = execution_terms(
                mark.price_paise, order.quantity, mark.daily_capacity_paise,
                spread_rate, instrument.fee_rate, Side.BUY,
            )
            if portfolio.cash.amount_paise + cash_delta < 0:
                raise ValueError("insufficient cash for executed price and fees")
            new_quantity = held + order.quantity
        elif order.side == Side.SELL:
            if order.quantity > held:
                raise ValueError("insufficient holdings; short positions are prohibited")
            execution_price, gross, fee, cash_delta, impact_rate = execution_terms(
                mark.price_paise, order.quantity, mark.daily_capacity_paise,
                spread_rate, instrument.fee_rate, Side.SELL,
            )
            if execution_price <= 0:
                raise ValueError("execution price is not positive")
            new_quantity = held - order.quantity
        else:
            raise ValueError("unknown order side")
        new_cash = portfolio.cash.amount_paise + cash_delta
        holdings = {item.instrument_id: item.quantity for item in portfolio.holdings}
        if new_quantity:
            holdings[order.instrument_id] = new_quantity
        else:
            holdings.pop(order.instrument_id, None)
        next_portfolio = Portfolio(
            client_id=order.client_id,
            cash=CashBalance(amount_paise=new_cash),
            holdings=tuple(Holding(instrument_id=key, quantity=quantity)
                           for key, quantity in sorted(holdings.items())),
            version=portfolio.version + 1,
        )
        fill = ExecutionFill(
            order_id=order.order_id, proposal_id=order.proposal_id,
            client_id=order.client_id, instrument_id=order.instrument_id,
            side=order.side, quantity=order.quantity,
            reference_price_paise=mark.price_paise,
            execution_price_paise=execution_price,
            gross_notional_paise=gross, fee_paise=fee,
            spread_rate=spread_rate, market_impact_rate=impact_rate,
            cash_delta_paise=cash_delta,
            portfolio_version_before=portfolio.version,
            portfolio_version_after=next_portfolio.version,
            simulation_day=order.simulation_day,
            authorization=order,
        )
        return fill, next_portfolio

    def _record_attempt(self, attempt: ExecutionAttempt) -> None:
        self._attempts.append(attempt)
        if self._event_writer:
            self._event_writer("EXECUTION_FAILURE", attempt.simulation_day, attempt.model_dump(mode="json"))
