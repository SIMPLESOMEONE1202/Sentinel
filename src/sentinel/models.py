"""Validated domain types used across the simulation."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Paise = Annotated[int, Field(ge=0)]
PositivePaise = Annotated[int, Field(gt=0)]
Units = Annotated[int, Field(ge=0)]
PositiveUnits = Annotated[int, Field(gt=0)]
Ratio = Annotated[Decimal, Field(ge=Decimal("0"), le=Decimal("1"))]


class DomainModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_assignment=True)


class ProfileId(StrEnum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"
    P5 = "P5"


class AssetClass(StrEnum):
    DEBT = "debt"
    EQUITY = "equity"
    GOLD = "gold"
    LIQUID = "liquid"
    DIVERSIFIED_DEBT = "diversified_debt"


class AccountStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"


class Rating(StrEnum):
    SOVEREIGN = "sovereign"
    AAA = "AAA"
    AA_PLUS = "AA+"
    AA = "AA"
    AA_MINUS = "AA-"
    A = "A"
    A_MINUS = "A-"
    BBB = "BBB"
    DEFAULT = "default"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class SyntheticEventType(StrEnum):
    DEPOSIT_SCHEDULE = "deposit_schedule"
    WITHDRAWAL_SCHEDULE = "withdrawal_schedule"
    PROFILE_CHANGE = "profile_change"
    KYC_CHANGE = "kyc_change"
    GLOBAL_ISSUER_RESTRICTION = "global_issuer_restriction"
    WITHDRAWAL = "withdrawal"
    DEPOSIT = "deposit"
    PROFILE_REVIEW_DUE = "profile_review_due"
    SCENARIO_GLOBAL_ISSUER_RESTRICTION = "scenario_global_issuer_restriction"


class CashBalance(DomainModel):
    amount_paise: Paise


class Holding(DomainModel):
    instrument_id: str = Field(min_length=1)
    quantity: Units


class Portfolio(DomainModel):
    client_id: str = Field(min_length=1)
    cash: CashBalance
    holdings: tuple[Holding, ...] = ()
    version: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def unique_holding_instruments(self) -> "Portfolio":
        ids = [holding.instrument_id for holding in self.holdings]
        if len(ids) != len(set(ids)):
            raise ValueError("portfolio may contain at most one holding per instrument")
        return self


class Client(DomainModel):
    client_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    profile: ProfileId
    portfolio: Portfolio
    account_status: AccountStatus
    kyc_valid: bool
    excluded_sectors: tuple[str, ...] = ()
    excluded_issuers: tuple[str, ...] = ()
    excluded_instruments: tuple[str, ...] = ()
    profile_review_due_day: int = Field(ge=0)
    onboarding_day: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def portfolio_belongs_to_client(self) -> "Client":
        if self.portfolio.client_id != self.client_id:
            raise ValueError("portfolio client_id must match client_id")
        return self


class Instrument(DomainModel):
    instrument_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    asset_class: AssetClass
    issuer: str = Field(min_length=1)
    sector: str | None = None
    rating: Rating
    product_risk: int = Field(ge=1, le=5)
    duration_years: Decimal | None = Field(default=None, ge=Decimal("0"))
    lot_size: PositiveUnits
    minimum_ticket_paise: PositivePaise
    daily_capacity_paise: PositivePaise
    fee_rate: Ratio
    spread_rate: Ratio
    price_collar: Ratio
    liquidity_haircut_pct: Ratio = Decimal("0")
    diversified: bool = False


class Order(DomainModel):
    order_id: str = Field(min_length=1)
    client_id: str = Field(min_length=1)
    instrument_id: str = Field(min_length=1)
    side: Side
    quantity: PositiveUnits
    limit_price_paise: PositivePaise
    portfolio_version: int = Field(ge=0)
    simulation_day: int = Field(ge=0)


class Trade(DomainModel):
    order: Order
    executed_price_paise: PositivePaise
    gross_notional_paise: PositivePaise
    fee_paise: Paise
    executed_day: int = Field(ge=0)


class MarketData(DomainModel):
    instrument_id: str = Field(min_length=1)
    price_paise: PositivePaise
    daily_capacity_paise: PositivePaise
    capacity_multiplier: Decimal = Field(gt=Decimal("0"))
    simulation_day: int = Field(ge=0)


class SyntheticEvent(DomainModel):
    event_id: str = Field(min_length=1)
    event_type: SyntheticEventType
    client_id: str | None = None
    day: int | None = Field(default=None, ge=0, le=503)
    amount_paise: Paise | None = None
    first_day: int | None = Field(default=None, ge=0, le=503)
    interval_days: int | None = Field(default=None, gt=0)
    last_day: int | None = Field(default=None, ge=0, le=503)
    profile: ProfileId | None = None
    valid: bool | None = None
    issuer: str | None = None
    restricted: bool | None = None
    scenario: str | None = None
    due_day: int | None = Field(default=None, ge=0, le=503)

    @model_validator(mode="after")
    def required_fields_match_event_type(self) -> "SyntheticEvent":
        schedule_types = {SyntheticEventType.DEPOSIT_SCHEDULE, SyntheticEventType.WITHDRAWAL_SCHEDULE}
        cash_types = {SyntheticEventType.DEPOSIT, SyntheticEventType.WITHDRAWAL}
        restriction_types = {
            SyntheticEventType.GLOBAL_ISSUER_RESTRICTION,
            SyntheticEventType.SCENARIO_GLOBAL_ISSUER_RESTRICTION,
        }
        if self.event_type in schedule_types:
            if not all((self.client_id, self.amount_paise is not None, self.first_day is not None,
                        self.interval_days is not None, self.last_day is not None)):
                raise ValueError("cash schedule requires client, amount, first_day, interval_days, last_day")
            if self.last_day < self.first_day:
                raise ValueError("cash schedule last_day must be on or after first_day")
        elif self.event_type in cash_types:
            if not self.client_id or self.day is None or self.amount_paise is None:
                raise ValueError("cash flow requires client_id, day, and amount_paise")
        elif self.event_type == SyntheticEventType.PROFILE_CHANGE:
            if not self.client_id or self.day is None or self.profile is None:
                raise ValueError("profile change requires client_id, day, and profile")
        elif self.event_type == SyntheticEventType.KYC_CHANGE:
            if not self.client_id or self.day is None or self.valid is None:
                raise ValueError("KYC change requires client_id, day, and valid")
        elif self.event_type in restriction_types:
            if not self.issuer or self.day is None or self.restricted is None:
                raise ValueError("issuer restriction requires issuer, day, and restricted")
            if self.event_type == SyntheticEventType.SCENARIO_GLOBAL_ISSUER_RESTRICTION and not self.scenario:
                raise ValueError("scenario issuer restriction requires scenario")
        elif self.event_type == SyntheticEventType.PROFILE_REVIEW_DUE:
            if not self.client_id or self.due_day is None:
                raise ValueError("profile review event requires client_id and due_day")
        return self


class AllocationBand(DomainModel):
    target: Ratio
    lower: Ratio
    upper: Ratio

    @model_validator(mode="after")
    def target_inside_band(self) -> "AllocationBand":
        if not self.lower <= self.target <= self.upper:
            raise ValueError("allocation target must lie within its hard band")
        return self


class PortfolioProfile(DomainModel):
    profile_id: ProfileId
    equity: AllocationBand
    debt: AllocationBand
    gold: AllocationBand
    cash_liquid: AllocationBand
    maximum_product_risk: int = Field(ge=1, le=5)
    minimum_non_sovereign_rating: Rating
    issuer_cap: Ratio
    instrument_cap: Ratio
    sector_cap: Ratio
    maximum_modified_duration_years: Decimal = Field(ge=Decimal("0"))
    minimum_five_day_liquidatable: Ratio


class GlobalPolicy(DomainModel):
    order_collar: Ratio
    minimum_trade_paise: PositivePaise
    maximum_trades_per_client_month: int = Field(gt=0)
    opposite_side_lockout_days: int = Field(ge=0)
    annual_fee_budget_ratio: Ratio
    daily_capacity_participation: Ratio
    profile_review_stale_days: int = Field(gt=0)
    cure_window_days: int = Field(gt=0)
    amber_rebalance_distance: Ratio
    simulation_month_days: int = Field(gt=0)
    buy_headroom: dict[str, Ratio]
    decimal_ratio_places: int = Field(gt=0, le=18)
    liquidity_reserve_paise: Paise
    cure_trade_churn_exemptions: bool = False


class PolicyConfiguration(DomainModel):
    global_policy: GlobalPolicy
    profiles: dict[ProfileId, PortfolioProfile]

    @model_validator(mode="after")
    def all_profiles_present(self) -> "PolicyConfiguration":
        expected = set(ProfileId)
        if set(self.profiles) != expected:
            raise ValueError("policy must define exactly profiles P1 through P5")
        for key, profile in self.profiles.items():
            if key != profile.profile_id:
                raise ValueError(f"profile key {key} does not match its profile_id")
        required_buffers = {"equity", "debt", "gold", "issuer", "instrument", "sector"}
        if set(self.global_policy.buy_headroom) != required_buffers:
            raise ValueError("buy_headroom must define equity, debt, gold, issuer, instrument, sector")
        return self
