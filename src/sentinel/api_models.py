"""Public FastAPI request and response shapes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from sentinel.audit_store import ChainVerification
from sentinel.market import MarketScenario
from sentinel.models import PolicyConfiguration


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HealthResponse(ApiModel):
    status: Literal["ok"]
    service: str


class RunRequest(ApiModel):
    scenario: MarketScenario = MarketScenario.BASELINE
    seed: int = Field(default=20270104, ge=0, le=2**32 - 1)
    adversarial_mode: bool = False
    total_days: int = Field(default=504, ge=1, le=504)


class RunItemResponse(ApiModel):
    run_id: str
    scenario: MarketScenario
    seed: int
    status: Literal["queued", "running", "completed", "failed"]
    completed_days: int = Field(ge=0)
    total_days: int = Field(gt=0, le=504)
    error: str | None = None
    created_at: str


class RunListResponse(ApiModel):
    items: list[RunItemResponse]
    limit: int
    offset: int


class ProgressResponse(ApiModel):
    run_id: str
    status: Literal["queued", "running", "completed", "failed"]
    completed_days: int = Field(ge=0)
    total_days: int = Field(gt=0, le=504)
    progress_ratio: str
    error: str | None = None


class MoneyView(ApiModel):
    paise: int = Field(ge=0)
    inr: str


class ProfileCounts(ApiModel):
    counts: dict[str, int]


class RiskCounts(ApiModel):
    green: int = Field(ge=0)
    amber: int = Field(ge=0)
    red: int = Field(ge=0)


class RunSummaryResponse(ApiModel):
    run_id: str
    status: Literal["queued", "running", "completed", "failed"]
    scenario: MarketScenario
    seed: int
    completed_days: int
    total_days: int
    client_count: int
    final_nav: MoneyView | None
    profile_distribution: ProfileCounts
    risk_zones: RiskCounts
    asset_allocation: dict[str, MoneyView]
    approved_decision_count: int
    executed_trade_count: int
    rejected_decision_count: int
    open_breach_count: int
    uncured_breach_count: int


class ClientListItemResponse(ApiModel):
    client_id: str
    name: str
    profile: str
    account_status: str
    kyc_valid: bool
    profile_review_due_day: int
    nav: MoneyView | None
    risk_zone: str | None


class ClientListResponse(ApiModel):
    items: list[ClientListItemResponse]
    limit: int
    offset: int


class HoldingResponse(ApiModel):
    instrument_id: str
    quantity: int
    price: MoneyView
    market_value: MoneyView
    nav_weight: str


class ClientDetailsResponse(ClientListItemResponse):
    cash: MoneyView | None
    holdings: list[HoldingResponse]
    excluded_sectors: list[str]
    excluded_issuers: list[str]
    excluded_instruments: list[str]
    open_breach_ids: list[str]


class NavPointResponse(ApiModel):
    day: int
    calendar_date: str
    nav: MoneyView


class NavHistoryResponse(ApiModel):
    client_id: str
    points: list[NavPointResponse]


class CashFlowResponse(ApiModel):
    event_id: str
    simulation_day: int
    calendar_date: str
    direction: str
    requested: MoneyView
    applied: MoneyView
    unpaid: MoneyView


class CashFlowListResponse(ApiModel):
    client_id: str
    items: list[CashFlowResponse]


class AllocationItemResponse(ApiModel):
    asset_class: str
    value: MoneyView
    weight: str


class AllocationResponse(ApiModel):
    client_id: str
    day: int
    nav: MoneyView
    allocation: list[AllocationItemResponse]
    holdings: list[HoldingResponse]


class TradeResponse(ApiModel):
    order_id: str
    proposal_id: str
    client_id: str
    instrument_id: str
    side: str
    quantity: int
    execution_price: MoneyView
    gross_notional: MoneyView
    fee: MoneyView
    simulation_day: int
    portfolio_version_after: int


class TradeListResponse(ApiModel):
    items: list[TradeResponse]
    limit: int
    offset: int


class RuleTraceResponse(ApiModel):
    rule_id: str
    status: str
    observed_value: str
    limit: str
    explanation: str


class DecisionResponse(ApiModel):
    decision_id: str
    proposal_id: str
    order_id: str
    client_id: str
    instrument_id: str
    side: str
    quantity: int
    outcome: str
    simulation_day: int
    portfolio_version: int
    rejection_explanations: list[str]
    rule_results: list[RuleTraceResponse]


class DecisionListResponse(ApiModel):
    items: list[DecisionResponse]
    limit: int
    offset: int


class BreachResponse(ApiModel):
    breach_id: str
    client_id: str
    rule_id: str
    scope_id: str
    status: str
    cause: str
    origin: str
    first_detected_day: int
    deadline_day: int
    last_observed_day: int
    observed_value: str
    limit_value: str
    resolved_day: int | None = None
    time_to_cure_days: int | None = None
    incident_recorded: bool
    resolution_source: str | None = None
    severity: str | None = None


class BreachListResponse(ApiModel):
    items: list[BreachResponse]
    incidents: list[dict]


class AuditResponse(ApiModel):
    run_id: str
    integrity: ChainVerification
    independent_audit: dict | None
    run_status: str
    completed_days: int
    total_days: int
    limitations: list[str] = Field(default_factory=list)
    chain_head: str


class TamperDemoResponse(ApiModel):
    run_id: str
    original_integrity_valid: bool
    tamper_detected: bool
    first_invalid_sequence: int | None
    first_invalid_event_id: str | None
    explanation: str
    original_unchanged: bool


class PolicyValidationResponse(ApiModel):
    valid: bool
    policy: PolicyConfiguration | None = None
    errors: list[dict] = Field(default_factory=list)
