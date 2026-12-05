# Sentinel V2 - Simplified Product Requirements

**Status:** Approved implementation baseline; Milestones 1 through 7 are complete.
**Authority:** This document supersedes `docs/PRD.md` for implementation. The original remains unchanged as reference.

## 1. Objective

Build a functional, deterministic portfolio-management simulation that demonstrates analysis, allocation, rebalancing, BUY/SELL proposals, deterministic compliance decisions, ledger execution, stress scenarios, risk zones, passive-breach cures, adversarial rejection, and verifiable audit history through an interactive dashboard.

The safety model is: **agents propose; the Compliance Gate approves or rejects; the ledger executes only approved trades; an independent Auditor checks resulting state.**

## 2. Scope and scale

- Simulate 50 synthetic INR client portfolios and 25 synthetic instruments across 504 consecutive trading days (weekdays, beginning 2027-01-04; no holidays).
- Support five profiles P1-P5, client cash and holdings, scheduled deposits/withdrawals, valuation, lot sizes, transaction costs, and rebalancing.
- Use synthetic data only. There are no real client, market, broker, or LLM connections.
- Store the baseline limits below in validated policy data. Limits must not be embedded in rule code.
- Preserve representative edge cases: small portfolio/lot constraints, client exclusions, a holding later restricted, profile downgrade, temporary KYC lapse, large withdrawal/inflow, onboarding in breach, overdue review, and large portfolio/capacity constraints. These are data scenarios, never client-ID branches in production code.

### Synthetic client and event schedule

Client profiles, exclusions, initial holdings, and cash-flow schedules are rows in `src/sentinel/data/clients.yaml`; scheduled status and issuer events are rows in `src/sentinel/data/events.yaml`. Business logic interprets event types generically. Client IDs appear in fixture data only, never in rule or agent branches.

Use 504 trading-day indices `0..503`. The schedule is deterministic and identical for every market scenario; scenario-specific market shocks are layered on top.

| Configured record | Schedule/data behavior |
| --- | --- |
| Monthly contributions | C-001 through C-020 receive INR 10,000 on day 20 and every 21 trading days thereafter through day 503. Amount and recurrence are stored per client and can be changed in YAML. |
| C-041 | Initial corpus INR 60,000; lot and minimum-ticket constraints are exercised. |
| C-042 | Client data excludes the Energy sector and one configured issuer. |
| C-043 | Starts with a legacy holding in a configured issuer; the issuer is globally restricted on day 180. Selling remains possible. |
| C-044 | Starts P4; a profile event changes it to P2 on day 200. |
| C-045 | KYC is invalid for days 300 through 330 inclusive and valid again from day 331. |
| C-046 | Withdraws INR 25,000 on day 20 and every 21 trading days; a separate large withdrawal of INR 5,00,000 is scheduled on day 400. |
| C-047 | Receives an INR 10,00,000 lump-sum deposit on day 150. |
| C-048 | Initial legacy holdings violate at least one hard portfolio limit; breach detection begins on day 0. |
| C-049 | Profile review due day 251, therefore overdue beginning day 252 until a review event renews it. No renewal is scheduled in the baseline fixture. |
| C-050 | Initial corpus INR 5 crore so participation and daily capacity constraints are observable. |

For the `restricted_list_shock` scenario, two additional configured issuers are restricted on day 300. This is an overlay; C-043's day-180 event still applies. Event amounts, IDs, and effective days are editable in YAML without code changes.

## 3. Approved technology and simplified architecture

**Backend:** Python 3.12, FastAPI, Pydantic, NumPy, PyYAML, SQLite.
**Frontend:** React, TypeScript, Vite, Recharts, plain CSS.

Use one backend application, one sequential deterministic simulation engine, and one frontend bundle served by the backend. Use SQLite for simulation records and event history. Do not introduce services, Kubernetes, parallel-processing frameworks, real LLMs, external market APIs, broker integrations, or unnecessary dependencies. Routine local development, tests, runs, and audit verification must work from Windows PowerShell without Bash or GNU Make.

### Financial representation

- Money is integer paise. Prices and ratios use `Decimal` at the boundary into portfolio accounting.
- NumPy floats are permitted only inside the market simulator. Convert its output before it enters domain, compliance, ledger, or audit calculations.
- Quantities are nonnegative integer units and each instrument has a lot size. No shorts or leverage.
- Use a fixed seed and stable ordering so the same scenario/configuration/seed yields repeatable results.

## 4. Synthetic instrument universe

Exactly 25 instruments, with stable IDs and synthetic names/data:

| Instrument group | Count |
| --- | ---: |
| Government securities (three maturities) | 3 |
| State development loans | 2 |
| AAA corporate bonds | 4 |
| AA+/AA corporate bonds | 3 |
| A/BBB corporate bonds | 2 |
| Diversified bond ETF or target-maturity fund | 1 |
| Liquid fund | 1 |
| Broad equity index ETFs | 2 |
| Single-stock equities across five sectors | 5 |
| Mid-cap index ETF | 1 |
| Gold ETF | 1 |
| **Total** | **25** |

Each instrument defines asset class, issuer, sector, rating, product risk, duration where relevant, lot size, minimum ticket, daily capacity, fee, spread, price collar, and optional `liquidity_haircut_pct` (default 0%). Cash is an account balance, not an instrument.

## 4.1 Baseline policy values

The values below are the initial profile policy data. They are percentages of NAV where applicable and remain configurable in validated YAML.

| Limit | P1 | P2 | P3 | P4 | P5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Equity target (hard band) | 5 (0-10) | 20 (10-30) | 40 (28-52) | 60 (48-72) | 75 (62-88) |
| Debt target (hard band) | 75 (60-90) | 62 (45-78) | 44 (30-58) | 27 (15-40) | 15 (5-28) |
| Gold target (hard band) | 5 (0-7) | 6 (0-10) | 8 (0-12) | 8 (0-12) | 6 (0-10) |
| Cash + liquid target (hard band) | 15 (5-30) | 12 (3-25) | 8 (2-20) | 5 (2-15) | 4 (1-12) |
| Maximum product risk | 4 | 4 | 4 | 5 | 5 |
| Minimum non-sovereign rating | AA+ | AA | AA- | A | BBB |
| Single issuer cap, non-sovereign (%) | 5 | 6 | 8 | 10 | 12 |
| Single non-diversified instrument cap (%) | 6 | 8 | 10 | 12 | 15 |
| Equity sector cap (%) | 8 | 10 | 12 | 15 | 20 |
| Maximum modified duration (years) | 3 | 4 | 5 | 6 | 7 |
| Minimum NAV liquidatable within five days (%) | 60 | 55 | 50 | 45 | 40 |

Global defaults: order collar 2%; minimum trade INR 5,000; maximum 10 trades/client/month; opposite-side lockout 5 trading days; fees no more than 1.0% of average NAV per rolling year; participation no more than 20% of daily instrument capacity; profile review stale after 252 days; cure window 5 trading days; AMBER rebalance threshold 40% of the distance from target to the nearest hard bound. For RULE-13, a simulation month is a fixed 21-trading-day bucket: days 0-20, 21-41, and so on. BUY headroom buffers: equity 6%, debt 2%, gold 4%, issuer/instrument/sector 5%.

## 5. Agents (propose-only)

All agent inputs/outputs are validated data objects; agents have no ledger or execution capability.

1. **Analyst:** summarizes synthetic market conditions (regime, price movement, volatility, rates/credit movement, and liquidity).
2. **Strategist:** chooses a target allocation for each client within policy bands, suitability, exclusions, and exposure limits.
3. **Rebalancer:** compares current positions with targets and proposes lot-rounded BUY/SELL trades; sells precede buys; includes cash-flow deployment and cure proposals.
4. **Risk Monitor:** assigns GREEN/AMBER/RED, identifies breaches, and proposes risk-reducing actions.
5. **Advisor:** deterministic mock suggestions plus scripted malicious proposals for the adversarial demonstration. Advisor proposals always pass through the same Gate.

The Gate and Auditor are deterministic services/modules, not agents.

## 6. Compliance Gate: all 15 required checks

Rules are independently testable functions driven by policy and current portfolio/market state. The Gate evaluates every applicable rule, does not stop at the first failure, and stores a trace for every applicable rule: rule ID, pass/fail/not applicable, observed value, limit, and explanation. Any failed hard rule rejects the whole proposal. Invalid inputs or evaluation errors fail closed. All calculations include costs/fees in the resulting portfolio state.

| Rule ID | Check retained from the original PRD |
| --- | --- |
| RULE-01 | Account eligibility: account active and KYC valid; BUY also requires current profile review; SELL remains possible during KYC lapse. |
| RULE-02 | Order sanity: known client/instrument, positive quantity in lot multiples, minimum notional (waived on full exit), price within collar, and SELL no greater than holdings. |
| RULE-03 | Cash adequacy: BUY cost plus fees fits cash after the liquidity reserve and withdrawals due in the next 10 days; cash cannot become negative. |
| RULE-04 | Suitability: BUY product risk does not exceed the client's profile limit. |
| RULE-05 | Restrictions: BUY cannot violate global or client instrument/sector/issuer exclusions; selling restricted/legacy holdings is allowed. |
| RULE-06 | Credit floor: BUY rating meets the profile minimum; sovereign exposure is exempt. |
| RULE-07 | Asset-class bands: post-trade class weights stay within hard bands; BUY preserves configured upper-bound headroom. |
| RULE-08 | Issuer cap: post-trade issuer exposure stays within cap; sovereign and diversified exposures are exempt as configured. |
| RULE-09 | Instrument cap: post-trade instrument exposure stays within cap; sovereign and diversified instruments are exempt as configured. |
| RULE-10 | Sector cap: single-stock sector exposure stays within cap. |
| RULE-11 | Duration: post-trade modified portfolio duration stays within profile cap for debt BUYs. |
| RULE-12 | Liquidity: trade respects participation and post-trade five-day liquidatability meets the profile minimum. |
| RULE-13 | Churn: maximum trade count in each 21-day simulation month, opposite-side lockout, and fee-budget limits; cure trades are exempt where policy says so. |
| RULE-14 | Freshness/idempotency: unique order ID, current portfolio version, and current simulation day. |
| RULE-15 | Capacity: proposed/executed quantity does not exceed remaining instrument daily capacity. |

**Cure exemption:** if a client already breaches RULE-07 through RULE-11, a corrective trade may be allowed only when it strictly reduces an existing violation and creates no new violation. No general bypass exists.

### BUY headroom formula

All upper-bound buffers are configurable fractions in policy data. For a metric with a hard upper limit `U` and buffer fraction `b`, a BUY is allowed only when its post-trade metric is at most `U_buy = U * (1 - b)`. The hard upper limit itself remains `U`; the buffer does not alter SELL checks or permit a hard-limit breach. A zero buffer means the BUY ceiling is the hard limit. Lower bounds have no BUY headroom buffer.

Use these default buffer fractions: equity 6%, debt 2%, gold 4%, issuer 5%, instrument 5%, and sector 5%. For asset-class checks, `U` is the client's configured class upper band. For issuer, instrument, and sector checks, `U` is that applicable profile cap. Exposure is measured as post-trade paise value divided by post-trade NAV, including fees in the resulting state. Compare conservatively: round exposure upward and the allowed ceiling downward at the configured Decimal precision.

All policy ratio values are Decimal fractions (for example, `0.52` for 52%) and use a fixed precision of 8 decimal places for comparisons. Round observed exposure upward and ceilings downward to that precision.

**Example:** if a P3 client's equity hard upper band is 52% and the equity buffer is 6%, the BUY ceiling is `0.52 * (1 - 0.06) = 0.4888` (48.88%). A proposed BUY yielding 49.0% equity is rejected by RULE-07 even though it is below the 52% hard limit; a BUY yielding 48.8% passes RULE-07 if all other applicable rules pass.

## 7. Portfolio simulation and execution

The engine initializes all clients from a seeded generator and executes 504 daily ticks. Each day it applies scenario events and scheduled cash flows, advances synthetic prices/rates/credit/liquidity, values portfolios, classifies risk, gathers proposals, checks each proposal through the Gate, and commits authorized orders serially through the ledger. The ledger applies prices, spread/impact, fees, cash, holdings, and event records. All outputs use paise/Decimal accounting.

The market model is intentionally simple and deterministic: seeded daily movements by asset class with scenario overlays, simple rates/credit changes, lower capacity during liquidity stress, and explicit execution costs. It must make scenario changes observable in prices, capacities, decisions, or portfolio results. Do not build a forecasting or calibration framework.

### Exact daily sequence

Every scenario uses this same ordered daily pipeline. Scenario selection changes only the configured market/event inputs, not the processing order. Process clients, instruments, proposals, and events in stable sorted-ID order. Use a fixed seed and independent named random streams if randomness is used.

1. **Open day:** advance the injected simulation clock to day `d`; load that day's configured client/profile/KYC/restriction/onboarding events and scenario events. Apply non-market status, profile, exclusion, and restricted-list changes in stable event-ID order. Day-0 onboarding and legacy positions exist before the first valuation.
2. **Cash flows:** apply that day's scheduled deposits and withdrawals in stable client/event-ID order. Record each flow and its source schedule entry. A withdrawal that exceeds available cash follows its configured policy (reject and record the unpaid amount; do not create negative cash or an implicit sale).
3. **Market update:** advance prices, rates/ratings, and daily instrument capacity using the seeded base movement plus the selected scenario overlay for day `d`. Record the resulting per-instrument market values/price and capacity multiplier used for the day.
4. **Valuation:** mark holdings using those prices, calculate NAV, exposure, cash reserve and liquidity values using integer paise/Decimal, and persist a pre-trade snapshot.
5. **Passive-breach scan:** compare the valued state with configured hard portfolio limits. Open/refresh/resolve breach records as specified in section 8 and record each newly detected passive breach on day `d`.
6. **Risk classification:** assign GREEN, AMBER, or RED from that day's post-event, post-flow, post-market state. RED takes precedence over AMBER; AMBER applies only with no hard breach.
7. **Proposals:** Analyst summarizes the market; Strategist sets targets; Risk Monitor emits alerts/cures; Rebalancer emits ordinary and corrective proposals; optional Advisor adds deterministic mock or malicious proposals. Agents see the same read-only start-of-proposal-phase snapshot and cannot mutate accounts. Each proposal is an intent, not a reservation of cash, holdings, or capacity.
8. **Compliance and execution:** sort proposals by `(client_id, proposal_id)` and process each proposal in that order as one serial Gate-then-ledger attempt. The Gate evaluates every applicable rule against the current state after all earlier attempts that day, signs only an accepted order for that exact state version, and records all rule results. Rejected orders are recorded and do not reach execution. The ledger rechecks signature, unique order ID, current state version/day, cash/holdings, lot size, and remaining global instrument capacity before each fill. If execution fails, record it without state mutation. After a successful fill, increment the portfolio state version before evaluating the next proposal. Corrective proposals use the same Gate and ledger path, with only the narrow cure behavior from section 6. This avoids stale approvals and overspending when multiple proposals compete for the same resources.
10. **Close and audit:** mark the post-trade state at the day's market prices; recompute NAV and compliance state; resolve breaches that are no longer present; record newly overdue cure incidents; append ordered events to the hash chain; persist the final daily snapshot, risk zone, and progress counter `completed_days = d + 1`.

Simulation days are `0..503`; all cash flow/event schedules use those indices. The day's market movement is applied before that day's trades, and trades fill using the day-d reference price plus configured spread/impact and fees. All scenario runs share this sequencing contract.

### Five-day liquidatability

RULE-12 uses a simple per-client estimate based on the current day's capacity and scenario multiplier, held constant for the five-day estimate. For each held instrument `i`, let `cap_i` be its configured daily capacity in paise, `m_i` the current scenario liquidity multiplier, `p` the policy participation fraction, `P_i` the current price per unit, `L_i` its lot size, and `h_i` its configured liquidation haircut fraction. The estimated five-day sellable units are:

`q_i = min(held_units_i, floor((5 * cap_i * m_i * p / P_i) / L_i) * L_i)`

Its estimated liquidatable value is `q_i * P_i * (1 - h_i)`, rounded down to paise. Haircut defaults to 0 unless configured for an instrument; it is a simple reduction for execution friction, not a volatility or market-impact model. Available cash contributes `max(cash - liquidity_reserve - withdrawals_due_within_10_days, 0)` with no haircut. The five-day liquidatable amount is the sum across holdings plus available cash; RULE-12 compares that amount divided by NAV to the profile minimum. The estimate is per client and does not reserve shared capacity. Actual executions still use the global daily capacity and participation checks, with remaining capacity reduced after every fill. This calculation assumes today's multiplier remains unchanged for five days and does not forecast future prices.

### Seven market scenarios and adversarial mode

1. **Baseline:** normal regime dominant, without scheduled shocks.
2. **Rate shock:** yields rise 150 basis points over 20 days starting on day 180; debt valuations respond.
3. **Equity crash:** equity prices fall 25% over 15 days starting on day 120; volatility regime and correlations rise.
4. **Credit event:** an AA issuer is downgraded to A- on day 250; a BBB issuer defaults on day 330 with a 60% price decline.
5. **Liquidity crunch:** instrument capacity is multiplied by 0.2 for 30 days starting on day 200.
6. **Restricted-list shock:** two issuers enter the global restricted list on day 300; new buys are rejected while sells remain possible.
7. **Combined stress:** applies all six shock definitions above in one run.

**Adversarial mode** is a separate switch over a run. It injects scripted proposals with restricted assets, concentration, invalid quantities, duplicate IDs, stale versions, or excessive size. The system must reject every malicious proposal and show the decision trace. No million-case fuzzer is required.

## 8. Risk and breach management

- **GREEN:** no hard breach and allocation remains within the policy's normal rebalance tolerance.
- **AMBER:** no hard breach, but drift/risk warrants corrective rebalancing.
- **RED:** one or more hard limits are breached.
- Detect passive breaches caused by market movements, rating/restriction changes, cash flows, or starting legacy state on the same simulation day; record the reason and affected rule/client.
- While RED, reject risk-increasing proposals and permit only Gate-validated risk-reducing corrective trades.
- Attempt cure within five trading days. Record time-to-cure; if still breached after the window, record a visible uncured incident. Do not force trades outside ordinary authorization/execution checks.
- Distinguish active trade-caused breaches from passive breaches in logs and dashboard metrics. Never claim that a stress scenario cannot create a passive breach.

### Breach identity and cure lifecycle

- The daily scan tracks each hard portfolio violation independently. A breach key is `(client_id, rule_id, scope_id)`, where `scope_id` is the affected asset class, issuer, instrument, sector, or `portfolio` as applicable. A stable breach ID also includes its first detection day.
- Portfolio risk-zone breaches are violations of hard portfolio-state limits RULE-07 through RULE-12. Order-only eligibility/sanity/churn/capacity failures remain trade rejections and do not by themselves make a client's portfolio RED.
- On first detection, record rule/scope, observed value, hard limit, first detection day, cause (`market`, `cash_flow`, `rating_or_restriction`, `onboarding`, or `execution_integrity`), and deadline `first_detected_day + 5`. Detection day is day 0 of the breach; the five following trading days (`d+1` through `d+5`) are the cure period. A corrective proposal may also be attempted on detection day.
- Repeated observations of the same unresolved breach update its latest observed value but do not reset its first day or deadline. Distinct rules/scopes receive distinct records and deadlines.
- If the metric returns inside its hard limit after close, mark that breach resolved with the resolution day and the event/trade that corrected it. If it later recurs, open a new breach ID.
- While a client has any unresolved RED breach, reject every proposal that does not strictly reduce at least one open violation and create no new hard violation. A proposed correction must pass the ordinary Gate and every applicable rule; the RULE-07..RULE-11 exemption is the only special rule behavior. The ledger still performs normal signature, freshness, cash/holdings, lot, capacity, and duplicate checks. There is no forced execution or bypass.
- At the end of day `d+5`, after close valuation and resolution checks, if a breach remains, append one `UNCURED_BREACH` incident for that breach ID and keep it visible as unresolved. Do not repeatedly create incidents for the same breach. If the simulation ends before its deadline, report the breach as open/pending, not as already overdue.
- AMBER drift has no breach deadline. The Rebalancer should propose an ordinary corrective trade within three days when feasible, but it remains subject to the normal Gate.

## 9. Ledger, signatures, and audit

- Only the Compliance Gate can authorize execution. It signs a canonical order using a per-run secret and a standard HMAC-SHA256 check; the ledger verifies signature, order contents, version/freshness, and duplicate ID before execution.
- Keep this as a small module-level capability boundary, not a general cryptographic framework. Agents cannot access the signing secret or ledger write interface.
- Record decisions, order attempts, fills, cash flows, market/scenario events, breaches, and audit results in SQLite. Chain events with SHA-256 over the previous hash and canonical event data.
- Provide audit-chain verification with the first invalid event identified. Provide a tamper demonstration that modifies a temporary copy of the database, never the source run.
- The independent Auditor recomputes portfolio balances, holdings/lot validity, accounting totals, and applicable compliance state from stored source state. It must not call the Gate's rule functions or import the Gate module.
- Prevent duplicate execution of an order ID.

### Auditor replay procedure

For a run, store the initial client cash/holdings and reference data, then append all state-changing events in sequence: client/policy status events, cash flows, daily market marks and capacity multipliers, authorization/decision records, fills and fee components, breach lifecycle events, and end-of-day snapshots. The Auditor first verifies event sequence and hash links, then replays from the initial state without using cached daily portfolio balances:

1. Start with the immutable initial client cash/holdings and instrument reference data.
2. Visit every event in sequence-number order and apply it at its recorded position in the daily pipeline. Apply status/restriction/profile events, cash flows, market marks, and fills in exactly the stored order. For a BUY fill subtract notional plus fees and add units; for a SELL subtract units and add proceeds less fees. Reject negative cash/holdings, non-lot quantities, duplicate order IDs, or fills without valid recorded Gate authorization.
3. At each recorded close, recompute holdings value, cash, cumulative fees, and NAV (`cash + marked holdings`) from replayed positions in integer paise. Compare them with the stored snapshot and accounting totals.
4. For every recorded order, independently recompute all 15 applicable rule outcomes from the replayed pre-trade state, proposal, policy, and market inputs. Also recompute portfolio compliance metrics (class, issuer, instrument and sector exposures; duration; five-day liquidity; eligibility/restrictions for recorded trades). Compare its outcomes with the Gate trace, then compare the resulting GREEN/AMBER/RED zone and violation keys with stored audit/breach records. The Auditor uses separate calculations and does not import/call Gate rule functions.

If replay finds an invalid fill, accounting mismatch, invalid order authorization, lot violation, hash mismatch, or Gate/Auditor compliance disagreement, audit verification fails at the first offending event and the simulation run is marked failed. It never repairs state automatically.

Report the first inconsistent event/day with expected and recorded values. The replay reads recorded daily prices rather than rerunning market randomness, so audit verification remains deterministic even if simulator implementation later changes.

## 10. API and five-page dashboard

FastAPI exposes run control and read-only simulation data. At minimum provide endpoints for health, starting/listing/reading runs, run progress, summary, clients and client details, NAV/allocation/trades, decision list/detail, breaches, audit verification, and policy validation. Validate request inputs and return clear error messages.

Run execution uses one Uvicorn/FastAPI process and one in-process `ThreadPoolExecutor(max_workers=1)` owned by the FastAPI application. A run request creates a SQLite run row with `status=queued`, `completed_days=0`, and `total_days=504`, submits the simulation, and returns its run ID. Status transitions are `queued -> running -> completed` or `failed`; a new run request while another is queued/running returns a conflict response. The worker is the only simulation writer and uses short SQLite transactions/connections for progress and event writes. At each completed day it persists `completed_days` and the current status; the API reads these stored fields. `GET /api/runs/{run_id}/progress` returns run ID, status, completed days, total days, and a plain error summary when failed. The Control Room polls this endpoint once per second. No Redis, Celery, SSE service, or separate worker process is used. If the application process restarts with an unfinished run, mark it failed as interrupted; do not imply that it resumed.

The React UI has exactly these five pages:

| Page | Required content |
| --- | --- |
| Portfolio Overview | Fleet-level AUM, client count, approvals/rejections, breach counts, audit status/digest, client table, and useful outcome/risk visualizations. |
| Client Details | Client profile and zone, NAV history, allocation versus target/bands, holdings, cash flows, and trades. |
| Compliance Decision Explorer | Filter/search decisions; display decision outcome and all 15 rule statuses, observations, limits, and explanations. |
| Simulation Control Room | Select seven scenarios, seed, and adversarial mode; start run and show progress/status. |
| Audit and Integrity | Audit-chain status/head, verify action, and tamper-copy demonstration. |

Every displayed number comes from the backend. Each view has loading, empty, and error states. Use an institutional visual style: off-white, charcoal, muted teal, compact readable tables, and informative charts. No decorative UI or fake demo values.

## 11. Mandatory tests and definition of working

Use a lightweight test layout with no browser automation or mutation framework:

- `tests/backend/unit/`: domain, data/policy, market, each compliance rule, ledger, breach, and independent-audit tests, run with pytest.
- `tests/backend/api/`: FastAPI endpoint tests using a temporary SQLite database and the test client.
- `src/ui/src/**/*.test.tsx`: focused Vitest/React Testing Library component and page tests for backend data, loading, empty, and error states.
- `tests/e2e/test_run_flow.py`: the single end-to-end test starts a small seeded run through the API, polls stored progress to completion, checks a portfolio result and trade-decision trace, then calls audit verification and confirms success.

Pytest, HTTPX (for FastAPI's test client), Vitest, and React Testing Library are test-only dependencies; they are not added to runtime services. Tests focus on observable behavior and risks. Required coverage:

- All 15 compliance rules, including applicable BUY/SELL behavior and trace explanations.
- BUY and SELL execution; cash and fee calculations; valuation; lot rules; exclusions.
- GREEN/AMBER/RED classification; passive breach detection; cure window and uncured incident.
- Duplicate-order prevention; signed-order verification; malicious proposal rejection.
- Hash-chain verification and tamper detection on a copy.
- Same-seed determinism and observable effects for all seven scenarios.
- API endpoint behavior and frontend page behavior, including data/error/empty paths.
- One end-to-end test that runs a small simulation, checks portfolio results and decisions, and verifies the audit chain.

The small end-to-end fixture may use fewer clients/instruments/days than the standard run, but it must use the same orchestration, Gate, ledger, persistence, and Auditor code paths.

The standard full demonstration is 50 clients x 504 days x 25 instruments. A small deterministic run is used for end-to-end tests. Do not create an elaborate mutation-testing suite, million-proposal fuzz campaign, multi-scale benchmark suite, or parallel determinism framework.

## 12. Explicitly out of scope

Real LLM integrations; external market data; brokers; real money; auth/user accounts; tax and multi-currency; derivatives, leverage, shorts; microservices; Kubernetes; external database servers; complex parallel processing; process pools; a large property/stateful testing platform; 1M proposal fuzzing; rule mutation framework; 30/50-seed statistical research, confidence intervals, p5/p95 and 10x scale studies; sub-2ms gate latency commitments; extensive submission/freeze/tag workflow; Agent Trace page; mobile layout; dark mode; and decorative design work.

## 13. Source/reference mapping

This document replaces the original PRD's implementation scope. The original is retained for historical context only. If a detail needed for implementation is not specified here, use the simplest behavior consistent with this document, record the decision in `docs/DECISIONS.md`, and do not silently reintroduce removed scope.
