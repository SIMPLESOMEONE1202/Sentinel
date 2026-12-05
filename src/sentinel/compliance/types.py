"""Proposal and decision records for the Compliance Gate."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Mapping

from pydantic import ConfigDict, Field

from sentinel.models import Client, Instrument, PolicyConfiguration, Portfolio, Rating, Side
from sentinel.market import MarketSnapshot
from sentinel.portfolio import PortfolioValuation
from sentinel.models import DomainModel


class RuleStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class DecisionOutcome(StrEnum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"


class RiskZone(StrEnum):
    GREEN = "GREEN"
    AMBER = "AMBER"
    RED = "RED"


class BreachCause(StrEnum):
    MARKET = "market"
    CASH_FLOW = "cash_flow"
    RATING_OR_RESTRICTION = "rating_or_restriction"
    ONBOARDING = "onboarding"
    EXECUTION_INTEGRITY = "execution_integrity"


class BreachOrigin(StrEnum):
    PASSIVE = "passive"
    ACTIVE_TRADE = "active_trade"


class TradeProposal(DomainModel):
    """An intent; fields stay permissive enough for RULE-02 to trace bad inputs."""

    proposal_id: str
    order_id: str
    client_id: str
    instrument_id: str
    side: str
    quantity: int
    proposed_price_paise: int
    simulation_day: int
    portfolio_version: int
    source: str = "rebalancer"
    corrective: bool = False


class RuleResult(DomainModel):
    rule_id: str
    status: RuleStatus
    observed_value: str
    limit: str
    explanation: str


class DecisionRecord(DomainModel):
    proposal_id: str
    order_id: str
    client_id: str
    instrument_id: str
    side: str
    quantity: int
    proposed_price_paise: int
    simulation_day: int
    portfolio_version: int
    outcome: DecisionOutcome
    rule_results: tuple[RuleResult, ...]
    rejection_explanations: tuple[str, ...] = ()
    fee_paise: int = Field(default=0, ge=0)
    projected_nav_paise: int | None = Field(default=None, ge=0)


@dataclass(frozen=True)
class TradeActivity:
    client_id: str
    instrument_id: str
    side: Side
    day: int
    fee_paise: int = 0


@dataclass(frozen=True)
class FeeActivity:
    day: int
    fee_paise: int
    nav_paise: int


@dataclass(frozen=True)
class ActiveBreachRef:
    breach_id: str
    client_id: str
    rule_id: str
    scope_id: str
    severity: Decimal


@dataclass(frozen=True)
class GateContext:
    clients: Mapping[str, Client]
    portfolios: Mapping[str, Portfolio]
    valuations: Mapping[str, PortfolioValuation]
    instruments: Mapping[str, Instrument]
    market: MarketSnapshot
    policy: PolicyConfiguration
    day: int
    withdrawals_due_paise: Mapping[str, int] = field(default_factory=dict)
    trade_history: tuple[TradeActivity, ...] = ()
    fee_history: tuple[FeeActivity, ...] = ()
    active_breaches: tuple[ActiveBreachRef, ...] = ()
    remaining_capacity_paise: Mapping[str, int] = field(default_factory=dict)
    seen_order_ids: frozenset[str] = frozenset()

    def client(self, client_id: str) -> Client | None:
        return self.clients.get(client_id)

    def portfolio(self, client_id: str) -> Portfolio | None:
        return self.portfolios.get(client_id)

    def valuation(self, client_id: str) -> PortfolioValuation | None:
        return self.valuations.get(client_id)

    def instrument(self, instrument_id: str) -> Instrument | None:
        return self.instruments.get(instrument_id)


def valid_side(proposal: TradeProposal) -> Side | None:
    try:
        return Side(proposal.side)
    except ValueError:
        return None


def rating_rank(rating: Rating) -> int:
    ranks = {
        Rating.DEFAULT: 0,
        Rating.BBB: 1,
        Rating.A_MINUS: 2,
        Rating.A: 3,
        Rating.AA_MINUS: 4,
        Rating.AA: 5,
        Rating.AA_PLUS: 6,
        Rating.AAA: 7,
        Rating.SOVEREIGN: 8,
    }
    return ranks[rating]
