"""Seeded synthetic market conditions and seven simple scenario overlays."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Iterable

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from sentinel.models import AssetClass, Instrument, MarketData, Rating, SyntheticEvent, SyntheticEventType
from sentinel.synthetic import load_event_configuration


class MarketScenario(StrEnum):
    BASELINE = "baseline"
    RATE_SHOCK = "rate_shock"
    EQUITY_CRASH = "equity_crash"
    CREDIT_EVENT = "credit_event"
    LIQUIDITY_CRUNCH = "liquidity_crunch"
    RESTRICTED_LIST_SHOCK = "restricted_list_shock"
    COMBINED_STRESS = "combined_stress"


class MarketConditions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    day: int = Field(ge=0)
    scenario: MarketScenario
    interest_rate_bps: Decimal
    credit_spread_bps: Decimal
    volatility_index: Decimal = Field(ge=Decimal("0"))
    correlation_index: Decimal = Field(ge=Decimal("0"), le=Decimal("1"))
    liquidity_multiplier: Decimal = Field(gt=Decimal("0"))


class MarketSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    day: int = Field(ge=0)
    scenario: MarketScenario
    instruments: dict[str, MarketData]
    ratings: dict[str, Rating]
    restricted_issuers: tuple[str, ...]
    conditions: MarketConditions

    @property
    def prices_paise(self) -> dict[str, int]:
        return {instrument_id: mark.price_paise for instrument_id, mark in self.instruments.items()}


class MarketSimulator:
    """Advance a seeded market one trading day at a time in stable instrument order."""

    def __init__(
        self,
        instruments: Iterable[Instrument],
        *,
        scenario: MarketScenario | str = MarketScenario.BASELINE,
        seed: int = 20270104,
        events: Iterable[SyntheticEvent] | None = None,
    ) -> None:
        self.instruments = tuple(sorted(instruments, key=lambda item: item.instrument_id))
        if len(self.instruments) != 25 or len({item.instrument_id for item in self.instruments}) != 25:
            raise ValueError("market simulator requires exactly 25 unique instruments")
        self.scenario = MarketScenario(scenario)
        self.seed = seed
        self._rng = np.random.default_rng(seed)
        self._events = tuple(events) if events is not None else self._load_events()
        self._current_day = -1
        self._rate_bps = 400.0
        self._credit_spread_bps = 100.0
        self._restricted_issuers: set[str] = set()
        self._ratings = {instrument.instrument_id: instrument.rating for instrument in self.instruments}
        self._prices: dict[str, int] = {}
        for instrument in self.instruments:
            low, high = self._initial_price_range(instrument.asset_class)
            self._prices[instrument.instrument_id] = int(self._rng.integers(low, high + 1))
        aa_issuer = next((item.issuer for item in self.instruments if item.rating == Rating.AA), None)
        self._downgrade_issuer = aa_issuer or next(
            (item.issuer for item in self.instruments if item.rating == Rating.AA_PLUS), None
        )
        self._default_issuer = next(
            (item.issuer for item in self.instruments if item.rating == Rating.BBB), None
        )

    @staticmethod
    def _load_events() -> tuple[SyntheticEvent, ...]:
        raw = load_event_configuration()
        return tuple(SyntheticEvent.model_validate(row) for row in raw["events"])

    @staticmethod
    def _initial_price_range(asset_class: AssetClass) -> tuple[int, int]:
        return {
            AssetClass.DEBT: (85_000, 115_000),
            AssetClass.DIVERSIFIED_DEBT: (90_000, 110_000),
            AssetClass.LIQUID: (9_000, 11_000),
            AssetClass.EQUITY: (50_000, 300_000),
            AssetClass.GOLD: (40_000, 180_000),
        }[asset_class]

    @property
    def prices_paise(self) -> dict[str, int]:
        return dict(self._prices)

    @property
    def current_day(self) -> int:
        return self._current_day

    def advance_day(self, day: int) -> MarketSnapshot:
        if day != self._current_day + 1:
            raise ValueError(f"market days must advance sequentially; expected {self._current_day + 1}, got {day}")
        self._current_day = day

        # Random draws are always made in stable order. Scenario overlays consume no extra draws.
        common_returns = {
            "debt": float(self._rng.normal(0.00001, 0.0012)),
            "equity": float(self._rng.normal(0.00025, 0.012)),
            "gold": float(self._rng.normal(0.0001, 0.008)),
            "liquid": float(self._rng.normal(0.00002, 0.0002)),
        }
        rate_move_bps = float(self._rng.normal(0.0, 1.5))
        credit_move_bps = float(self._rng.normal(0.0, 0.4))
        liquidity_base = float(np.clip(1.0 + self._rng.normal(0.0, 0.025), 0.90, 1.05))
        daily_volatility = abs(float(self._rng.normal(0.12, 0.025)))
        correlated_stress_move = float(self._rng.normal(0.0, 0.008))

        shocked_rate_step = self._rate_shock_step(day)
        rate_move_bps += shocked_rate_step
        self._rate_bps += rate_move_bps
        self._credit_spread_bps += credit_move_bps

        if self._has_shock("credit_event"):
            if day == 250 and self._downgrade_issuer:
                self._credit_spread_bps += 150.0
                for instrument in self.instruments:
                    if instrument.issuer == self._downgrade_issuer:
                        self._ratings[instrument.instrument_id] = Rating.A_MINUS
                        self._prices[instrument.instrument_id] = max(1, int(round(self._prices[instrument.instrument_id] * 0.97)))
            if day == 330 and self._default_issuer:
                self._credit_spread_bps += 1_000.0
                for instrument in self.instruments:
                    if instrument.issuer == self._default_issuer:
                        self._ratings[instrument.instrument_id] = Rating.DEFAULT
                        self._prices[instrument.instrument_id] = max(1, int(round(self._prices[instrument.instrument_id] * 0.40)))

        self._apply_restriction_events(day)
        liquidity_multiplier = 0.2 if self._has_shock("liquidity_crunch") and 200 <= day <= 229 else liquidity_base
        equity_crash_return = (0.75 ** (1.0 / 15.0) - 1.0) if self._has_shock("equity_crash") and 120 <= day <= 134 else 0.0
        equity_stress_active = self._has_shock("equity_crash") and 120 <= day <= 134
        if equity_stress_active:
            daily_volatility += 0.25

        for instrument in self.instruments:
            key = self._return_bucket(instrument.asset_class)
            base_return = common_returns[key]
            idiosyncratic = float(self._rng.normal(0.0, 0.002 if key != "equity" else 0.006))
            daily_return = base_return + idiosyncratic
            if equity_stress_active:
                # A shared shock raises market-wide co-movement while scaling up daily variance.
                daily_return = daily_return * 1.5 + correlated_stress_move
            if key == "debt":
                duration = float(instrument.duration_years or Decimal("0"))
                daily_return -= duration * rate_move_bps / 10_000.0
            scenario_factor = 1.0 + equity_crash_return if key == "equity" else 1.0
            updated = int(round(self._prices[instrument.instrument_id] * (1.0 + daily_return) * scenario_factor))
            self._prices[instrument.instrument_id] = max(1, updated)

        marks: dict[str, MarketData] = {}
        for instrument in self.instruments:
            capacity = max(1, int(instrument.daily_capacity_paise * liquidity_multiplier))
            marks[instrument.instrument_id] = MarketData(
                instrument_id=instrument.instrument_id,
                price_paise=self._prices[instrument.instrument_id],
                daily_capacity_paise=capacity,
                capacity_multiplier=Decimal(str(round(liquidity_multiplier, 8))),
                simulation_day=day,
            )

        conditions = MarketConditions(
            day=day,
            scenario=self.scenario,
            interest_rate_bps=Decimal(str(round(self._rate_bps, 8))),
            credit_spread_bps=Decimal(str(round(self._credit_spread_bps, 8))),
            volatility_index=Decimal(str(round(daily_volatility, 8))),
            correlation_index=Decimal("0.85") if equity_stress_active else Decimal("0.25"),
            liquidity_multiplier=Decimal(str(round(liquidity_multiplier, 8))),
        )
        return MarketSnapshot(
            day=day,
            scenario=self.scenario,
            instruments=marks,
            ratings=dict(self._ratings),
            restricted_issuers=tuple(sorted(self._restricted_issuers)),
            conditions=conditions,
        )

    def _has_shock(self, shock: str) -> bool:
        return self.scenario == MarketScenario.COMBINED_STRESS or self.scenario.value == shock

    def _rate_shock_step(self, day: int) -> float:
        if self._has_shock("rate_shock") and 180 <= day <= 199:
            return 150.0 / 20.0
        return 0.0

    @staticmethod
    def _return_bucket(asset_class: AssetClass) -> str:
        if asset_class in (AssetClass.DEBT, AssetClass.DIVERSIFIED_DEBT):
            return "debt"
        if asset_class == AssetClass.EQUITY:
            return "equity"
        if asset_class == AssetClass.GOLD:
            return "gold"
        return "liquid"

    def _apply_restriction_events(self, day: int) -> None:
        for event in sorted(self._events, key=lambda item: item.event_id):
            if event.day != day or event.event_type not in (
                SyntheticEventType.GLOBAL_ISSUER_RESTRICTION,
                SyntheticEventType.SCENARIO_GLOBAL_ISSUER_RESTRICTION,
            ):
                continue
            if event.event_type == SyntheticEventType.SCENARIO_GLOBAL_ISSUER_RESTRICTION:
                if self.scenario != MarketScenario.COMBINED_STRESS and event.scenario != self.scenario.value:
                    continue
            if event.restricted:
                self._restricted_issuers.add(event.issuer or "")
            else:
                self._restricted_issuers.discard(event.issuer or "")
