export type Money = { paise: number; inr: string };
export type Scenario =
  | 'baseline'
  | 'rate_shock'
  | 'equity_crash'
  | 'credit_event'
  | 'liquidity_crunch'
  | 'restricted_list_shock'
  | 'combined_stress';
export type RunStatus = 'queued' | 'running' | 'completed' | 'failed';

export interface RunItem {
  run_id: string;
  scenario: Scenario;
  seed: number;
  status: RunStatus;
  completed_days: number;
  total_days: number;
  error: string | null;
  created_at: string;
}
export interface Progress { run_id: string; status: RunStatus; completed_days: number; total_days: number; progress_ratio: string; error: string | null }

export interface RunSummary {
  run_id: string;
  status: RunStatus;
  scenario: Scenario;
  seed: number;
  completed_days: number;
  total_days: number;
  client_count: number;
  final_nav: Money | null;
  profile_distribution: { counts: Record<string, number> };
  risk_zones: { green: number; amber: number; red: number };
  asset_allocation: Record<string, Money>;
  approved_decision_count: number;
  executed_trade_count: number;
  rejected_decision_count: number;
  open_breach_count: number;
  uncured_breach_count: number;
}

export interface ClientRow {
  client_id: string;
  name: string;
  profile: string;
  account_status: string;
  kyc_valid: boolean;
  profile_review_due_day: number;
  nav: Money | null;
  risk_zone: string | null;
}

export interface Holding {
  instrument_id: string;
  quantity: number;
  price: Money;
  market_value: Money;
  nav_weight: string;
}

export interface ClientDetail extends ClientRow {
  cash: Money | null;
  holdings: Holding[];
  excluded_sectors: string[];
  excluded_issuers: string[];
  excluded_instruments: string[];
  open_breach_ids: string[];
}

export interface NavPoint { day: number; calendar_date: string; nav: Money }
export interface AllocationRow { asset_class: string; value: Money; weight: string }
export interface Allocation { client_id: string; day: number; nav: Money; allocation: AllocationRow[]; holdings: Holding[] }
export interface CashFlow {
  event_id: string;
  simulation_day: number;
  calendar_date: string;
  direction: string;
  requested: Money;
  applied: Money;
  unpaid: Money;
}
export interface Trade {
  order_id: string;
  proposal_id: string;
  client_id: string;
  instrument_id: string;
  side: string;
  quantity: number;
  execution_price: Money;
  gross_notional: Money;
  fee: Money;
  simulation_day: number;
  portfolio_version_after: number;
}
export interface RuleTrace {
  rule_id: string;
  status: 'PASS' | 'FAIL' | 'NOT_APPLICABLE';
  observed_value: string;
  limit: string;
  explanation: string;
}
export interface Decision {
  decision_id: string;
  proposal_id: string;
  order_id: string;
  client_id: string;
  instrument_id: string;
  side: string;
  quantity: number;
  outcome: 'ACCEPTED' | 'REJECTED';
  simulation_day: number;
  portfolio_version: number;
  rejection_explanations: string[];
  rule_results: RuleTrace[];
}
export interface Breach {
  breach_id: string;
  client_id: string;
  rule_id: string;
  scope_id: string;
  status: string;
  cause: string;
  origin: string;
  first_detected_day: number;
  deadline_day: number;
  last_observed_day: number;
  observed_value: string;
  limit_value: string;
  resolved_day: number | null;
  time_to_cure_days: number | null;
  incident_recorded: boolean;
  resolution_source?: string | null;
  severity?: string | null;
}
export interface BreachList { items: Breach[]; incidents: Record<string, unknown>[] }
export interface Audit {
  run_id: string;
  integrity: { valid: boolean; first_invalid_sequence: number | null; first_invalid_event_id: string | null; event_count: number; explanation: string };
  independent_audit: { passed: boolean; findings: string[]; fee_total_paise: number; fill_count: number; limitations?: string[] } | null;
  run_status: string;
  completed_days: number;
  total_days: number;
  limitations: string[];
  chain_head: string;
}
export interface TamperResult {
  run_id: string;
  original_integrity_valid: boolean;
  tamper_detected: boolean;
  first_invalid_sequence: number | null;
  first_invalid_event_id: string | null;
  explanation: string;
  original_unchanged: boolean;
}
export interface Policy {
  global_policy: Record<string, unknown>;
  profiles: Record<string, {
    profile_id: string;
    equity: { target: string; lower: string; upper: string };
    debt: { target: string; lower: string; upper: string };
    gold: { target: string; lower: string; upper: string };
    cash_liquid: { target: string; lower: string; upper: string };
    [key: string]: unknown;
  }>;
}
