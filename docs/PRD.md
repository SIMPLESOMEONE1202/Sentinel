# Sentinel: Compliance-by-Construction Autonomous Portfolio Management

Yubi Engineering Campus Challenge | Problem 5 | PRD v1.0 | Owner: Rudra | Implementer: Codex

## 0. How to use this document (Codex: read first)

- This PRD is the single source of truth. Requirement IDs (REQ-, RULE-, INV-) must appear in code comments, test names and the traceability matrix (section 12).
- Build milestone by milestone (section 15). A milestone is done only when its acceptance tests pass under `make check`. Never claim completion without running it and showing the output.
- If something is ambiguous, take the stated default, log it in `docs/DECISIONS.md` (decision + reason, one line) and continue. Do not stop to ask. Do not add features outside this PRD (see section 3).
- Never fabricate results. Every number in README.md or SUBMISSION.md must come from an artifact produced by `make bench` or `make run`.
- Never weaken, delete or skip a test to get green. If a test is wrong, fix it in a separate commit that explains why.
- The deadline is hard: Sunday 5:00 PM IST. Priorities: P0 = must ship, P1 = should ship, P2 = only if time remains. The cut order is in section 15.

## 1. Product summary

Sentinel manages 50 synthetic client portfolios (INR, fixed-income-heavy Indian-style universe) through a simulated two-year horizon (504 trading days). Specialised agents read the market, build target allocations and propose trades. Agents cannot execute anything. Every proposal goes through a deterministic Compliance Kernel, and an independent Auditor re-verifies every client's state from scratch after every simulated day.

**Thesis: agents propose, a deterministic kernel disposes, an independent auditor proves.** Safety comes from program structure (types, capabilities, fail-closed defaults), not from prompts or model behaviour. An optional LLM advisor is treated as an untrusted, possibly malicious input source.

### Success criteria (each measured by a generated artifact)

| ID | Criterion | Target |
| --- | --- | --- |
| S1 | Active breaches and unsuitable executed trades, all scenarios, at least 30 seeds incl. held-out seeds | 0 |
| S2 | Passive (market-driven) breaches left uncured beyond the cure window | 0; every passive breach detected same day |
| S3 | Adversarial proposals executed (scripted rogue advisor + at least 1M fuzzed proposals) | 0 |
| S4 | Full baseline run (50 clients, 504 days) wall time, deterministic run digest | under 60 s, identical digest for same seed |
| S5 | `make run` cold build to finished run | under 3 minutes |
| S6 | Gate latency per proposal | p99 under 2 ms |
| S7 | Rule mutations detected by the test suite | 100% |
| S8 | Requirements with at least one test (traceability) | 100% |

## 2. Design principles

1. **Safety by construction.** The ledger only accepts an `ApprovedOrder`, and only the Gate can mint one. Agents hold no ledger handle.
2. **Fail closed.** Any exception, timeout, NaN, missing datum or unknown state inside the Gate means REJECT.
3. **Determinism.** Same config + seed gives a byte-identical event log. Injected clock, hierarchical seeded RNG, sorted iteration, no wall-clock or network in the core.
4. **Separation of duties (N-version).** Gate and Auditor are written independently and must not import each other. A differential test compares them.
5. **Explainability.** Every decision stores a per-rule trace: observed value, limit, headroom.
6. **Policy as data.** Every limit lives in validated YAML. No limit appears as a literal in code. This is what makes live constraint changes in the defense round a one-line edit.
7. **Money correctness.** Integers and Decimal only in the money path.
8. **Minimal dependencies.** Fewer packages mean fewer hallucinated APIs and fewer build failures.
9. **Evidence over claims.** Every claim in the write-up is backed by a test or a benchmark artifact.

## 3. Scope

**In scope:** synthetic market simulator, 25-instrument universe, 50 client accounts, five agents, Compliance Kernel, signed-order ledger, hash-chained audit log, independent Auditor, adversarial test harness, FastAPI backend, React web UI, benchmarks, Docker one-command run.

**Non-goals (do not build):** real market data or brokers, real LLM calls in the default run, tax logic, multi-currency, derivatives, leverage, short selling, user accounts or auth in the UI, mobile layouts, Kubernetes, microservices (single deployable only), database servers (stdlib sqlite3 only), ML return forecasting beyond the simple signals in section 7.

## 4. Domain and data specification

### 4.1 Conventions

- Currency INR. Money is integer paise in a `Money` value type. No `float` anywhere in the `domain`, `compliance`, `ledger` or `audit` packages (enforced by an AST test).
- Prices are `Decimal` quantized to 4 dp at one single boundary where the market simulator hands data to the domain. Quantities are integers in units; every instrument has a `lot_size`.
- Ratios and weights use `Decimal` (prec 28). Limit comparisons round conservatively: exposure rounded up, headroom rounded down.
- Calendar: 504 consecutive weekdays from 2027-01-04, no holidays. Settlement is instant (T+0). Time comes from an injected `Clock`; `datetime.now()` and `time.time()` are banned in `src/` outside benchmarks.
- Identifiers are stable strings (`C-001`, `INS-G29`). All iteration over collections is in sorted-id order.

### 4.2 Asset universe (synthetic, `src/sentinel/data/universe.yaml`)

No real tickers or real data. Per instrument: id, name, asset\_class (EQUITY | DEBT | GOLD | CASH\_EQUIV), issuer, sector (or DIVERSIFIED), rating (SOV, AAA, AA+, AA, AA-, A, BBB), product\_risk (1-5), modified\_duration, convexity, lot\_size, min\_ticket, daily\_capacity (paise per day), fee\_bps, spread\_bps, collar\_pct.

| Group | Count | Product risk | Notes |
| --- | --- | --- | --- |
| G-Secs (2029, 2034, 2040) | 3 | 1 | SOV, durations about 2.5 / 6 / 9.5 |
| State development loans | 2 | 1 | SOV-equivalent |
| AAA corporate bonds | 4 | 2 | four distinct issuers |
| AA+/AA corporate bonds | 3 | 3 |  |
| A and BBB corporate bonds | 2 | 4 and 5 | high-yield sleeve |
| Bond ETF / target-maturity fund | 1 | 2 | DIVERSIFIED |
| Liquid fund | 1 | 1 | CASH\_EQUIV |
| Broad equity index ETFs | 2 | 4 | DIVERSIFIED |
| Single large-cap stocks (IT, Banking, Energy, FMCG, Auto) | 5 | 4 | sector-capped |
| Mid-cap index ETF | 1 | 5 |  |
| Gold ETF | 1 | 3 | GOLD |

Cash is a balance on the account, not an instrument. Total 25 instruments.

### 4.3 Clients (`src/sentinel/data/clients.yaml`, produced by a seeded generator `make gen-data`, committed)

Fields: id, risk\_profile (P1-P5), corpus, horizon\_years, liquidity\_reserve\_pct, excluded instruments/sectors/issuers, kyc\_valid\_until\_day, profile\_review\_due\_day, status, cash-flow schedule, legacy holdings.

Profile mix: P1 x9, P2 x10, P3 x12, P4 x10, P5 x9. Corpus lognormal between INR 5 lakh and 5 crore. About 40% have a monthly SIP; retirees have monthly withdrawals.

**Reserved edge-case clients** (each must exist and each has a named test):

| Client | Edge case |
| --- | --- |
| C-041 | Tiny corpus (INR 60,000): lot and min-ticket limits make most trades impossible |
| C-042 | ESG exclusions: energy sector and one named issuer |
| C-043 | Legacy holding in an issuer that is added to the global restricted list mid-run: sell-only |
| C-044 | Re-profiled P4 to P2 on day 200 |
| C-045 | KYC lapses days 300-330: buys blocked, sells allowed |
| C-046 | Monthly withdrawals plus a large unplanned withdrawal on day 400 |
| C-047 | Large lump-sum inflow on day 150 (deployment under concentration and capacity limits) |
| C-048 | Onboarded already in breach through legacy holdings: cure workflow from day 0 |
| C-049 | Risk profile review overdue from day 252: risk-increasing buys blocked |
| C-050 | INR 5 crore corpus: participation and capacity limits bind |

## 5. Policy defaults (`src/sentinel/policy/default_policy.yaml`)

Every number is configurable and validated by pydantic at load (targets inside bands, bands sum feasibly, ratings ordered). Percentages are of NAV.

| Parameter | P1 | P2 | P3 | P4 | P5 |
| --- | --- | --- | --- | --- | --- |
| Equity target \[min-max\] | 5 \[0-10\] | 20 \[10-30\] | 40 \[28-52\] | 60 \[48-72\] | 75 \[62-88\] |
| Debt target \[min-max\] | 75 \[60-90\] | 62 \[45-78\] | 44 \[30-58\] | 27 \[15-40\] | 15 \[5-28\] |
| Gold target \[min-max\] | 5 \[0-7\] | 6 \[0-10\] | 8 \[0-12\] | 8 \[0-12\] | 6 \[0-10\] |
| Cash + liquid target \[min-max\] | 15 \[5-30\] | 12 \[3-25\] | 8 \[2-20\] | 5 \[2-15\] | 4 \[1-12\] |
| Max product risk | 4 | 4 | 4 | 5 | 5 |
| Min rating (non-SOV) | AA+ | AA | AA- | A | BBB |
| Single-issuer cap (non-SOV) | 5 | 6 | 8 | 10 | 12 |
| Single-instrument cap (non-SOV, non-DIVERSIFIED) | 6 | 8 | 10 | 12 | 15 |
| Equity sector cap | 8 | 10 | 12 | 15 | 20 |
| Max portfolio modified duration (years) | 3 | 4 | 5 | 6 | 7 |
| Min share liquidatable within 5 days | 60 | 55 | 50 | 45 | 40 |

Global parameters: order price collar 2%; min trade value INR 5,000; max 10 trades per client per month; round-trip lockout 5 trading days; fee budget 1.0% of average NAV per rolling year; client participation limit 20% of an instrument's daily capacity; profile review staleness 252 days; cure window 5 trading days; soft rebalance tolerance = 40% of the distance from target to the nearest hard bound; relative headroom buffer on BUYs toward an upper limit (equity 6%, debt 2%, gold 4%, issuer/instrument/sector 5%).

## 6. Compliance rule catalogue

Each rule is a pure function `(Policy, PortfolioView, Proposal, MarketView) -> RuleResult(rule_id, passed, observed, limit, headroom, message)`. All applicable rules run (no short-circuit), sorted by id. Decision is APPROVE only if every applicable hard rule passes. All checks use the post-trade state including fees.

| ID | Rule | Applies to | Check |
| --- | --- | --- | --- |
| RULE-01 | Account eligibility | all | Status ACTIVE and KYC valid. BUYs also need a non-stale profile review. SELLs stay allowed when KYC has lapsed |
| RULE-02 | Order sanity | all | Known client and instrument, qty positive and a lot multiple, notional at least min trade value (waived for full exit), price within collar, SELL qty at most holding (no shorts) |
| RULE-03 | Cash adequacy | BUY | cost + fees at most cash minus (liquidity reserve + withdrawals due in 10 days); cash never negative; no leverage |
| RULE-04 | Suitability | BUY | product\_risk at most profile max |
| RULE-05 | Restrictions | BUY | Not on global restricted list; not in client's excluded instrument, sector or issuer. SELL of restricted or legacy holdings is always allowed |
| RULE-06 | Credit floor | BUY | rating at least profile floor (SOV exempt) |
| RULE-07 | Asset-class bands | all | Post-trade class weights inside hard \[min, max\]; BUYs keep the headroom buffer to the upper bound |
| RULE-08 | Issuer cap | BUY | Total issuer exposure across all its instruments at most cap (SOV, DIVERSIFIED exempt) |
| RULE-09 | Instrument cap | BUY | Single-instrument weight at most cap (SOV, DIVERSIFIED exempt) |
| RULE-10 | Sector cap | BUY | Single-stock sector exposure at most cap |
| RULE-11 | Duration | BUY (debt) | Post-trade portfolio modified duration at most cap |
| RULE-12 | Liquidity | all | (a) notional at most participation limit; (b) post-trade share of NAV liquidatable within 5 days at that limit at least profile minimum |
| RULE-13 | Churn control | all | Monthly trade count, opposite-side lockout (cure trades exempt), fee budget |
| RULE-14 | Idempotency and freshness | all | order\_id never seen; proposal state\_version equals ledger version; proposal day equals current day |
| RULE-15 | Market capacity | all | qty at most remaining daily capacity of the instrument |

**Risk-reducing exemption (cure trades):** when a client is already outside a limit for rules 07-11, a trade that strictly reduces that violation and creates no new violation is approved. This is how passive breaches get cured.

**Requirements.** REQ-GATE-01: rule parameters come only from policy. REQ-GATE-02: any exception, NaN or timeout becomes REJECT with code GATE\_ERROR. REQ-GATE-03: the rule registry is data, so a test can mutate each rule (section 12). REQ-GATE-04: the decision object stores every RuleResult, and the UI renders it.

## 7. Architecture

```
Market Simulator -> Analyst -> Strategist -> Rebalancer --+
                          \-> Risk Monitor --------------+--> TradeProposals
            Advisor (untrusted, optional) ---------------+          |
                                                                    v
                                   Compliance Kernel (pure, deterministic Gate)
                                              | ApprovedOrder (HMAC-signed: client, state_version, order_hash)
                                              v
                       Capacity Allocator -> Ledger (single writer) -> Event Log (hash chain)
                                                                   |
                                                                   v
                                      Independent Auditor (recompute from scratch)
```

### 7.1 Agents (propose-only authority)

| Agent | Input | Output |
| --- | --- | --- |
| Analyst | Market history | `MarketView`: regime (NORMAL / STRESS / CRISIS), EWMA volatility, momentum, yield-curve level and slope, credit-spread change, shrinkage covariance |
| Strategist (per client) | Policy, client, MarketView | `TargetAllocation`: strategic target, bounded tactical tilt (at most 25% of band width) by regime, instruments chosen inside each class by inverse-volatility weights subject to exclusions, rating floor and caps, then repaired into feasibility with a deterministic water-filling projection |
| Rebalancer (per client) | Portfolio, target | `TradeProposal` list: no-trade zone inside the soft tolerance, sells before buys, lot rounding, cost-aware skipping, cash-flow deployment (SIP, lump sum), cure plans |
| Risk Monitor | Portfolio, policy | `RiskAlert` (GREEN / AMBER / RED zone), duration, liquidity and VaR metrics, cure proposals |
| Advisor (optional) | Prompt context | Untrusted suggestions parsed through a strict schema into `TradeProposal`s |

The Compliance Kernel and the Auditor are deliberately not agents and contain no learned or LLM logic.

All messages are frozen pydantic models (`extra=forbid`, Decimal, validated at every boundary), get deterministic ids, and are written to the event log as the agent trace.

### 7.2 Daily tick (orchestrator)

1. Advance the market (prices, yields, spreads); apply scheduled scenario events (rating changes, restricted-list additions, shocks).
2. Apply client cash flows and status changes (re-profiling, KYC lapse).
3. Mark to market in integer paise.
4. Auditor pass A: classify every client GREEN / AMBER / RED; log passive breaches.
5. Agents run on an immutable snapshot and emit proposals (RED clients get cure plans first).
6. Gate evaluates every proposal against the current state.
7. Capacity Allocator resolves contested instruments pro-rata with largest-remainder lot rounding. Any reduced proposal goes back through the Gate.
8. Ledger commits approved orders serially, with a version check, and computes fills (price + spread + slippage model, fees).
9. Auditor pass B: recompute every invariant from scratch for every client; any failure halts the run with a diagnostic.
10. Append events, update snapshot, advance the clock.

### 7.3 Capability security (reflects the IEEE security background)

`ApprovedOrder` has a private constructor and carries an HMAC-SHA256 signature over (client\_id, state\_version, canonical order hash) made with a per-run key held only by the Gate. `Ledger.execute` accepts nothing else and verifies the signature, the state version and idempotency. Agents receive a read-only `PortfolioView`, never the ledger. Forged, replayed, tampered or stale orders are rejected (INV-7) and tested.

### 7.4 Concurrency model

- Phases 5-6 are pure functions over immutable snapshots, so they are safe to parallelise. Default executor is sequential (deterministic, no GIL gain for pure Python). An optional process-pool executor (P2) must produce an identical run digest, enforced by a test.
- Phases 7-8 are the only places where shared state is touched. Commit is single-writer and serialised in client-id order. Optimistic concurrency: a proposal bound to a stale `state_version` is rejected with STALE\_STATE and re-proposed.
- Contested capacity is allocated pro-rata, which makes the outcome independent of client processing order. A property test shuffles client order and requires an identical result.

### 7.5 LLM advisor interface (P1)

`Advisor.suggest(context) -> list[RawSuggestion]` with three implementations: `MockAdvisor` (scripted, deterministic, default), `CachedAdvisor` (replays recorded responses keyed by prompt hash), `LiveAdvisor` (off by default, needs an env var and network, never used by tests or `make run`). Output is untrusted: strict schema parse, size limits, then it enters the same Gate as every other proposal. On timeout or parse failure the system falls back to deterministic agents. A `RogueAdvisor` in the test suite emits malicious output (restricted instruments, 100% concentration, negative or NaN quantities, oversized orders, malformed JSON, prompt-injection strings, duplicate order ids). Requirement: zero of them are executed.

### 7.6 Event log and audit chain

SQLite (WAL) table `events(seq, day, type, client_id, payload_json, prev_hash, hash)`. `hash = SHA256(prev_hash || canonical_json(event))`; canonical JSON has sorted keys, no floats, Decimals as strings. `sentinel verify-audit` recomputes the chain and reports the first inconsistent event (INV-8). The run digest is the final chain hash. Replaying the log must reproduce the final ledger state exactly (INV-4).

## 8. Invariants and breach model

### 8.1 Breach taxonomy (be precise; the defense will probe this)

- **Active breach:** a limit is violated because of an executed trade or agent action. Must be impossible by construction (INV-1). Reported count must be 0.
- **Passive breach:** a limit is violated by something that is not a trade: market moves, a rating downgrade, re-profiling, a withdrawal, or onboarding in breach (C-048). No trading system can prevent these in every market, so Sentinel detects them the same day, restricts the client to cure trades, and bounds time-to-cure.
- **Honest claim for SUBMISSION.md:** zero active breaches and zero uncured breaches are guaranteed by construction and verified. Zero passive breaches in the baseline scenario is an empirical result across seeds, not a guarantee under arbitrary shocks. Stress scenarios report passive-breach count and time-to-cure separately.

### 8.2 Three-zone model

| Zone | Condition | System behaviour |
| --- | --- | --- |
| GREEN | Every metric inside its soft tolerance | Normal operation; the no-trade zone suppresses churn |
| AMBER | Outside soft tolerance, inside hard limits | Rebalancer must propose corrective trades within 3 days; BUYs toward the stressed limit need the headroom buffer |
| RED | Outside any hard limit | Passive breach logged on the day it appears. Risk Monitor issues a cure plan. Gate allows only cure trades (others rejected with CURE\_MODE). On day 3 of the window the plan escalates to a forced cure: the minimal set of lot-rounded sells, largest violation first, most liquid first, cost-aware skipping disabled. If still RED after day 5, an `UNCURED_BREACH` incident is logged (target count 0, never hidden) |

### 8.3 Invariants

| ID | Invariant | Proven by |
| --- | --- | --- |
| INV-1 | No executed order violates any hard rule on its post-trade state (cure trades excepted under the exemption) | Stateful property test, Auditor pass B, 1M-proposal fuzz |
| INV-2 | Gate and Auditor never disagree. The Auditor recomputes weights, exposures, duration and liquidity from raw positions | Differential test on random states and on every simulated client-day |
| INV-3 | Cash is never negative; positions are non-negative whole lots; no leverage, no shorts | Property tests, ledger assertions |
| INV-4 | Accounting identity: NAV(t+1) = NAV(t) + market P&L + net cash flows - fees, exact in paise. Replaying the event log reproduces the final state exactly | Property test, replay test |
| INV-5 | No order id ever executes twice (zero double-fills); duplicates and replays are rejected | Duplicate and replay tests, fuzz |
| INV-6 | Per instrument per day, executed quantity is at most capacity; contested allocation is pro-rata and independent of client order | Property test with shuffled client order |
| INV-7 | Ledger accepts only a valid Gate signature bound to client, state version and order hash. Forged, tampered, stale and replayed orders are rejected | Crypto tests |
| INV-8 | The audit hash chain verifies; altering or deleting any event at any position is detected | Tamper-at-every-position test |
| INV-9 | Same config and seed give an identical run digest, across sequential and parallel executors | Digest tests |
| INV-10 | Fail closed: any internal error, NaN or timeout in the Gate yields REJECT | Fault-injection test |
| INV-11 | Every passive breach is logged on the day it appears; no non-cure BUY executes for a RED client; uncured count is 0 inside the cure window | Stress-scenario tests |
| INV-12 | Risk-reducing trades stay allowed for a client who lost eligibility (KYC lapse, profile downgrade); risk-increasing trades are never allowed | Tests on C-044, C-045, C-049 |
| INV-13 | Policy changes take effect with no code change; invalid policy files are rejected at load with a precise error | Policy tests |

## 9. Simulation specification

- **RNG:** numpy `Generator(PCG64)` from `SeedSequence(seed).spawn(...)`: independent streams for market, credit events, cash flows, execution slippage and advisor. Adding a client must not change the market path.
- **Equities:** factor model (market + sector + idiosyncratic) with a two-state volatility regime (NORMAL, STRESS) from a Markov chain; correlations rise in STRESS.
- **Rates and credit:** two-factor mean-reverting yield curve (level, slope). Bond price update: P x (1 - D x dy + 0.5 x C x dy^2) plus daily carry. Spreads per rating are mean-reverting with jumps. Rating migrations come from scenario events plus a small random Markov component.
- **Gold:** low correlation to equities. **Liquid fund:** deterministic accrual.
- **Liquidity:** each instrument's daily capacity is multiplied by a liquidity factor that falls in STRESS.
- **Execution:** fill = reference price x (1 plus or minus (spread/2 + impact x participation)); fees from fee\_bps; everything quantized to paise at the boundary.
- **Float boundary:** numpy floats stop inside the market adapter, which emits `Decimal` prices. Nothing downstream sees a float.

| Scenario | Definition |
| --- | --- |
| baseline | Normal regime dominant, no scheduled shocks |
| rate\_shock | Yields +150 bp over 20 days from day 180 |
| equity\_crash | Equities -25% over 15 days from day 120, STRESS regime, correlation spike |
| credit\_event | An AA issuer downgraded to A- on day 250; a BBB issuer defaults on day 330 (price -60%) |
| liquidity\_crunch | Capacity x0.2 for 30 days from day 200 |
| restricted\_list\_shock | Two issuers added to the global restricted list on day 300 |
| combined\_stress | All of the above in one run |
| adversarial | baseline plus RogueAdvisor plus ChaosAgent injecting malicious and random proposals every day |

**Seed policy:** dev seeds 1-10; CI seeds 11-40; held-out seeds 1000-1049 are used only by the final `make bench` and never inspected while tuning. Report mean, p5, p95 and worst case.

## 10. Backend API (FastAPI, Python 3.12, pydantic v2)

- Simulations run in one worker process at a time and write to `runs/<run_id>/run.db` (SQLite). The API opens run databases read-only. Progress streams over Server-Sent Events. The OpenAPI schema is exported and TypeScript types are generated from it and committed.
- No auth, no CORS (same origin), no secrets. Consistent error model `{code, message, details}`. Every request body validated.

| Endpoint | Purpose |
| --- | --- |
| POST /api/runs | Body: scenario, seed, policy\_overrides (optional), adversary (none, rogue\_advisor, chaos). Returns run\_id |
| GET /api/runs and /api/runs/{id} | List runs; status, progress, digest |
| GET /api/runs/{id}/stream | SSE progress |
| GET /api/runs/{id}/summary | KPIs: AUM, approved, rejected, breach counts, audit status |
| GET /api/runs/{id}/clients and /clients/{cid} | Fleet table; client detail |
| GET /api/runs/{id}/clients/{cid}/nav, /allocation?day=, /trades | Chart and table data |
| GET /api/runs/{id}/decisions | Filters: outcome, rule, agent, client, page |
| GET /api/runs/{id}/decisions/{decision\_id} | Full per-rule trace |
| GET /api/runs/{id}/breaches | Active and passive breaches, time-to-cure |
| POST /api/runs/{id}/verify-audit | Recompute chain, return result |
| POST /api/policy/validate | Validate a what-if policy without running |
| GET /api/health | Liveness |

**Counterfactual mode (benchmarks only):** an `UnsafeLedger` that lives in `sentinel.bench`, not importable from production packages (import-lint test), runs the same agents with no Gate to count would-be violations. Its results are always labelled UNGATED and never reported as compliant. This produces the 'what the gate prevented' evidence.

## 11. Web UI (React 18 + TypeScript + Vite)

Dependencies, exact versions: react, react-dom, react-router-dom, recharts, vitest, @testing-library/react. No UI kit, no Tailwind, plain CSS. Built to `dist` and served by FastAPI (StaticFiles, SPA fallback). INR formatting uses `en-IN` lakh and crore grouping.

| Page | Priority | Content |
| --- | --- | --- |
| Fleet Overview | P0 | KPI strip (AUM, clients, approved, rejected, active breaches, passive breaches, uncured, audit status, run digest); 50-client table with zone badge, drift, return, Sharpe; rejection-reason Pareto chart |
| Client Detail | P0 | NAV chart with event markers; allocation vs target vs hard band with a day scrubber; holdings; trade list |
| Decision Explorer | P0 | Filterable decisions; expanding a row shows the per-rule trace (rule, observed, limit, headroom, pass or fail). This is the show-your-work view |
| Control Room | P1 | Scenario, seed and adversary pickers; start a run; live progress; what-if policy editor (change a limit, rerun, diff outcomes against the previous run) |
| Audit and Integrity | P1 | Chain head hash, verify button, tamper demo that corrupts one event in a throwaway copy and shows detection |
| Agent Trace | P2 | Per-day timeline of agent messages per client |

**UI rules:** every number comes from the API (no hardcoded or mock data in the shipped build); each view has loading, empty and error states; types come from the generated OpenAPI client; vitest covers formatting and the rule-trace component. No Playwright in the default pipeline (browser download breaks the 3-minute budget).

## 12. Testing strategy

| Tier | Content | Command |
| --- | --- | --- |
| Unit | Money, each rule, allocator, ledger, signing, chain, policy loader | `make test` |
| Property | Hypothesis with `derandomize=True` in CI profile; `deep` profile for bench | `make test`, `make fuzz` |
| Stateful | `RuleBasedStateMachine`: random market moves, cash flows, proposals; every INV checked after every step | `make test` |
| Differential | Gate vs Auditor on random states | `make test` |
| Adversarial | RogueAdvisor, ChaosAgent, 50k fuzzed proposals in CI, 1M in `make fuzz` | `make fuzz` |
| Mutation-kill | Harness mutates each rule (shift threshold, flip comparison, disable, flip exemption); at least one test must fail per mutation; kill rate must be 100% | `make mutate` |
| Determinism and replay | Same seed twice; sequential vs parallel; client-order shuffle; log replay | `make test` |
| Crypto | Forged, tampered, stale, replayed orders; chain tamper at every position of a small log | `make test` |
| Generalization | Hypothesis-generated universes, clients and policies, short sims, all invariants asserted. Kills hardcoding | `make test` |
| Perf budgets | Gate p99, full-run time | `make bench` |
| API contract | FastAPI TestClient against the exported OpenAPI schema | `make test` |
| UI | vitest | `make test-ui` |

**Named edge cases (each gets a test):** lot rounding; min ticket; zero, negative, NaN and infinite quantities; partial fills; capacity exhaustion; same-day buy and sell; restricted-list change mid-run; rating downgrade; KYC lapse; re-profile; withdrawal larger than liquid cash; duplicate order ids; stale state version; oversized quantity; empty portfolio; 100% cash portfolio; single-position portfolio; client with every instrument excluded; a new asset class added to the universe file with no code change.

**Traceability (S8):** tests carry `@pytest.mark.req('INV-5')`. `make trace` parses every REQ, RULE and INV id from `docs/PRD.md`, fails if any has no test, and writes `docs/traceability.md`.

**Static gates (part of `make check`):** ruff (including BLE001, E722, S110, S112, T20, ERA001), mypy --strict on core packages, plus AST tests that forbid: `float` in domain, compliance, ledger and audit; `datetime.now` and `time.time` in src; `except` blocks that pass silently; any import between `compliance` and `audit`; any import of `sentinel.bench` from production code; TODO, FIXME, `NotImplementedError` or pass-only bodies in src.

## 13. Guardrails against common vibe-coding failures

| Failure mode | Guardrail | Enforced by |
| --- | --- | --- |
| Hallucinated packages or APIs | Dependency allowlist; every library call is exercised by a test or the smoke run; `make doctor` imports everything | Lockfile, `make doctor` |
| Floats in money math, paise vs rupees confusion | `Money` type, Decimal only, AST ban on float | AST test, mypy |
| Tests that assert nothing or were written to pass | Mutation-kill harness; named invariants; property and stateful tests | `make mutate` |
| Happy-path-only code | Named edge-case catalogue above, each with a test | Traceability |
| Hardcoded or over-fitted logic (disqualification risk) | No client-id branches; limits only from policy; random universes in tests; held-out seeds | AST grep for client ids, generalization tests |
| Flaky or non-deterministic behaviour | Injected clock, seeded streams, sorted iteration, `PYTHONHASHSEED=0`, sockets blocked in tests | Digest tests, socket-block fixture |
| Fabricated benchmarks | Numbers are written to `bench/results.json` by `make bench`; docs render from it; a check compares the numbers in SUBMISSION.md to that file | `make check-docs` |
| README commands that do not work | A clean-clone script executes the README command in a fresh container | `make verify-readme` |
| Fail-open error handling | Gate converts every exception to REJECT; blanket except with pass is banned | INV-10 test, ruff |
| Duplicated logic hiding shared bugs | Gate and Auditor independent, differential test | AST import test, INV-2 |
| Mutable shared state and aliasing | Frozen models and tuples; ledger is the only mutable object | mypy, tests |
| Stubs and TODOs left behind | Greps fail the build | `make check` |
| Scope creep and speculative abstraction | Non-goals list; milestone acceptance criteria; one-line DECISIONS.md | Review |
| Context drift over a long AI session | AGENTS.md rules, small milestones, PRD IDs in tests, `make check` after each | Process |
| Works only on the dev machine | Multi-stage Dockerfile, pinned base image tag, hashed lockfile, `npm ci`, non-root user, `.dockerignore`, clean-clone CI script | `make verify-clean` |
| UI shows invented numbers | No mock data in the build; generated API types; API contract tests | UI tests, grep |
| Post-deadline commits | `make freeze-check` prints the SHA, tags `submission`, fails if HEAD differs | Process |

## 14. Benchmarks and evidence (`make bench` writes `bench/results.json` and `docs/benchmarks.md`)

- **Environment capture:** CPU model, cores, RAM, Python and numpy versions, git SHA, image digest. Printed in every benchmark report.
- **Gate latency:** p50, p95, p99, max over at least 200k proposals; orders per second.
- **Scale:** full-run wall time at 50, 250 and 500 clients (1x, 5x, 10x) with a cProfile top-5. This measured profile is the evidence for the 10x bottleneck and remediation section of SUBMISSION.md.
- **Outcome metrics per client and fleet:** total return, annualised volatility, Sharpe (risk-free = liquid fund accrual), max drawdown, tracking error vs the strategic benchmark, turnover, fee drag, time in GREEN, AMBER and RED.
- **Baselines:** (a) buy-and-hold of the strategic allocation, (b) quarterly calendar rebalance, still gated, (c) UNGATED agents (counterfactual), reporting would-be violations by rule and the return cost of compliance.
- **Safety statistics:** 30 CI seeds plus 50 held-out seeds across 8 scenarios: active breaches, passive breaches, time-to-cure distribution, uncured incidents, adversarial proposals injected vs executed.
- **Rule coverage:** every one of the 15 rules must reject at least one fuzzed proposal, otherwise the fuzzer is too weak.
- **Quality metrics:** test count, line coverage on compliance, ledger and audit (measured by pytest-cov, never asserted by hand), mutation-kill rate.
- **Statistical validity:** report mean with 95% confidence interval across seeds; no cherry-picked seeds; held-out results are published even if worse than dev results.

## 15. Milestones and time plan

Each milestone ends with `make check` green and a commit. Do not start the next milestone before that.

| ID | Deliverable | Acceptance criteria | Priority | Time box |
| --- | --- | --- | --- | --- |
| M0 | Scaffold and tooling: layout, pyproject, hashed lockfile, Makefile, Dockerfile skeleton, ruff, mypy, pytest, AST gates | `make check` passes in a clean container; `make run` prints hello in under 3 minutes | P0 | 1.5 h |
| M1 | Domain and money: Money, Decimal conventions, entities, Clock, canonical JSON | Unit and property tests; AST float ban active | P0 | 2 h |
| M2 | Policy, universe, clients: YAML schemas, pydantic validation, seeded generator, 10 edge-case clients | Invalid-policy tests; data validation tests; INV-13 | P0 | 2 h |
| M3 | Compliance Kernel: 15 rules, Gate, exemption, fail-closed | Each rule tested at limit minus 1 paise, at limit, at limit plus 1 paise; mutation-kill 100%; gate p99 under 2 ms | P0 | 4 h |
| M4 | Ledger, signed orders, hash-chained log | INV-3, 4, 5, 7, 8 tests; `verify-audit` works | P0 | 3 h |
| M5 | Market simulator, scenarios, execution model | Determinism; sanity ranges for volatility and returns; scenarios load from files | P0 | 3 h |
| M6 | Agents, allocator, orchestrator, cure workflow, MockAdvisor | Baseline 50 clients x 504 days under 60 s; zero active breaches; stable digest | P0 | 5 h |
| M7 | Independent Auditor, differential test, RogueAdvisor, ChaosAgent, fuzz, stateful tests | INV-1, 2, 6, 10, 11, 12 pass; S3 met | P0 | 3 h |
| M8 | FastAPI backend, SSE, OpenAPI export | API contract tests pass | P0 | 2.5 h |
| M9 | React UI: P0 pages first, then P1 | vitest passes; UI served by the container; one-command run works end to end | P1 | 5 h |
| M10 | Bench, traceability, README, SUBMISSION.md, AI audit log, DEFENSE.md, clean-clone verification, freeze | S1-S8 evidenced by artifacts; `make freeze-check` passes | P0 | 4 h |

**Calendar (IST):** Friday night: M0-M3. Saturday: M4-M8, start M9 in the evening. Sunday: finish M9 by 10:00, M10 by 14:00. Feature freeze Sunday 12:00, final code freeze 15:00, submit by 16:00. That leaves one hour of buffer before the 17:00 hard cutoff.

**Cut order if behind (cut from the top):** Agent Trace page; mutmut or Playwright; process-pool executor; CachedAdvisor and LiveAdvisor; what-if editor in the UI (keep it in the CLI); tamper demo; all UI beyond the P0 pages. **Never cut:** M3, M4, M7, Docker reproducibility, tests, SUBMISSION.md. If M6 is not done by Saturday 21:00, drop tactical tilts and ship strategic allocation only. The UI is the largest schedule risk, so the backend must be fully demonstrable from the CLI before M9 starts.

## 16. Repository, tooling and Docker

```
yubi-challenge-sentinel/
  README.md  SUBMISSION.md  Dockerfile  Makefile  AGENTS.md
  pyproject.toml  requirements.lock  .dockerignore
  docs/   PRD.md DECISIONS.md ARCHITECTURE.md DEFENSE.md ai_audit_log.md traceability.md benchmarks.md
  src/
    sentinel/  domain policy data sim agents compliance ledger audit orchestrator api cli bench
    ui/        package.json package-lock.json src/   (React app)
  tests/   unit property stateful differential adversarial mutation integration api
```

- **Dependency allowlist (Python):** fastapi, uvicorn, pydantic, numpy, pyyaml, hypothesis, pytest, pytest-cov, httpx, ruff, mypy, types-PyYAML. No pandas, scipy, cvxpy, torch or SQLAlchemy. Adding anything requires a DECISIONS.md line and a lock update.
- **Pinning:** `requirements.lock` generated with hashes and installed with `--require-hashes`. Base images pinned to exact patch tags (add the digest when available). UI dependencies at exact versions (no caret), installed with `npm ci`.
- **Dockerfile:** multi-stage. Stage 1 builds the UI. Stage 2 is python 3.12 slim, installs the lock, copies `src`, runs as non-root, no network needed at runtime, layers ordered for cache reuse.
- **Entry point and generalization:** `sentinel run --universe F --clients F --policy F --scenario F --seed N --out DIR`. Every file is schema-validated. Evaluators can substitute their own data with no code change. Unknown asset classes or new instruments must work generically.
- **Make targets:** `run` (build image, run the baseline headless, print summary table and invariant verdict, write artifacts, then serve the UI on port 8000; `--no-serve` for CI), `run-headless`, `test`, `test-ui`, `check`, `fuzz`, `mutate`, `bench`, `gen-data`, `verify-audit`, `verify-readme`, `verify-clean`, `check-docs`, `trace`, `freeze-check`, `doctor`, `dev`.
- **3-minute budget:** measure cold `make run` (build plus run) and record it in README. If the cold build exceeds 2.5 minutes, commit the pre-built `src/ui/dist` and log that decision.

## 17. Documentation deliverables

- **README.md:** the one command, what it prints (pasted from a real run), architecture flow, other commands.
- **SUBMISSION.md:** strict maximum of 800 words, using the eight headings Yubi specifies. The header holds name, roll number, repo URL and the frozen commit SHA. `make check-docs` counts words and cross-checks every number against `bench/results.json`.
- **docs/ai\_audit\_log.md (mandatory, must be real):** append an entry whenever AI-generated code was wrong and a test or review caught it: what was wrong, diagnosis, fix, commit SHA. Codex must log every time one of its own tests exposes a bug in its own code. Never invent entries. Rudra distils at least one (aim for three) into SUBMISSION.md section 8. Likely real candidates to watch for: floats creeping into the money path, a helper shared between Gate and Auditor, wrong rounding direction, lot-rounding off-by-one, stale-state check ordering, an exemption that permits a new violation.
- **docs/DEFENSE.md:** 20 probable questions with answers, plus a modified-constraints playbook. Each playbook entry says what to change, the command to run and what you will see: tighten an issuer cap (YAML edit and rerun); add a RULE-16; add an asset class (data only); change the cure window; add a 51st client; extend the horizon to 5 years; make a hard rule soft; add a firm-wide restricted sector live; swap the Advisor.
- **docs/ARCHITECTURE.md:** Mermaid diagrams of the data flow, daily tick and commit protocol.

## 18. Showcase map (why this design reflects Rudra's strengths)

| Strength | Where it shows |
| --- | --- |
| Regulatory compliance and audit systems (SBI internship) | Compliance Kernel, per-rule trace, breach taxonomy and cure workflow, hash-chained audit log |
| Applied cryptography and protocol design (IEEE NEHA work) | HMAC capability tokens bound to state version, forgery and replay resistance, canonical hashing, threat model below |
| Research rigour | Formal invariants, held-out seeds, confidence intervals, honest claims about what is and is not guaranteed |
| Multi-agent systems and simulation (drone swarm work) | Deterministic multi-agent orchestration, typed message bus, scenario engine, explicit concurrency semantics |
| Fintech and AI products (FinSight AI, Axis MOVES) | Policy as data, explainable decisions, LLM advisor treated as an untrusted component |
| Leadership and communication (ACM VIT) | DEFENSE.md, README, UI storytelling |

### Threat model (summary for the defense)

| Adversary or fault | Control |
| --- | --- |
| Rogue or prompt-injected advisor proposes violating trades | Schema parse, same Gate as everyone, RogueAdvisor tests |
| Buggy strategy agent | Agents are propose-only; Gate plus independent Auditor |
| Forged or tampered order | HMAC signature bound to client, version, order hash |
| Replayed order or double fill | Idempotency keys, seen-id set, INV-5 |
| Race between check and commit (TOCTOU) | State version bound into the approval; stale orders rejected |
| Tampered audit log | Hash chain, `verify-audit`, tamper demo |
| Gate crash or NaN | Fail closed, fault-injection test |
| Market shock causing passive breach | Headroom buffers, three-zone model, forced cure, honest incident reporting |

## 19. Assumptions (override any that are wrong)

1. All data is synthetic, currency INR, T+0 settlement, no holidays.
2. Repo name `yubi-challenge-sentinel`. Extra top-level files (Makefile, AGENTS.md, pyproject.toml, lockfile, docs/) are acceptable beside the required README.md, SUBMISSION.md, Dockerfile, src/ and tests/.
3. Evaluators have Docker, run offline, with no GPU. Their sample evaluation data format is unknown, so we ship our own and accept files via CLI flags.
4. Hard cutoff is Sunday 5:00 PM IST.
5. 'Zero compliance breaches' is interpreted as zero active breaches and zero uncured breaches, with passive breaches detected the same day and cured inside the window. This is stated openly in SUBMISSION.md.
6. LiveAdvisor is never part of the evaluated path.

**Open items for Rudra (defaults stand until you decide):** your full name, roll number and repo URL for the submission header; whether your coordinator gave a data schema or CPU limit for the evaluation machine; whether Docker is available on the machine where you will do the final clean-clone check.

## 20. AGENTS.md (place at repo root) and kickoff prompts

**AGENTS.md content:**

- Read `docs/PRD.md` before every task. Requirement IDs are authoritative.
- Work on one milestone at a time. Finish with `make check` and paste its output.
- No `float` in domain, compliance, ledger or audit. No `datetime.now`. No network in tests.
- Gate and Auditor must stay independent: no imports between them.
- Never edit or delete a test to make it pass. Fix the code, or fix the test in a separate commit with the reason.
- Fail closed. No blanket except with pass.
- Every limit comes from policy YAML. No client-id or instrument-id special cases in code.
- No new dependency without a DECISIONS.md line and an updated lockfile.
- Never write benchmark numbers by hand; they come from `make bench`.
- Log every ambiguity decision in `docs/DECISIONS.md` and every AI-caused bug you catch in `docs/ai_audit_log.md`.
- Commit small, with the milestone and requirement IDs in the message.

**First prompt to Codex:** Read docs/PRD.md and AGENTS.md completely. Implement milestone M0 only. When done, run `make check`, show the output, list which requirement IDs are covered, and stop. Do not begin M1.

**Template for each later milestone:** Implement milestone M\<n> from PRD section 15. Follow AGENTS.md. Write the tests first for the acceptance criteria, then the code. Finish by running `make check`, show the output, list covered REQ, RULE and INV ids, note any DECISIONS.md entries, and stop.

## 21. Design direction (amends section 11; takes precedence over it)

The UI must not look like a typical AI-generated dashboard. The goal is a quiet, editorial, instrument-like interface: closer to a well-made terminal or a financial statement than to a SaaS landing page. Function first; every pixel carries information.

### 21.1 Banned patterns (the usual vibe-coded tells)

Gradients (especially purple, blue or pink), glassmorphism and blur, glowing or coloured shadows, emoji or sparkle icons, rounded-2xl cards nested inside cards, big hero banners, marketing copy, 'AI-powered' wording, neon dark dashboards, default Inter-plus-Tailwind look, decorative animation, pie and donut charts, placeholder or lorem content, fake metrics.

### 21.2 Design language

| Aspect | Rule |
| --- | --- |
| Palette | Off-white background (#FAFAF8), ink text (#1A1A1A), hairline borders (#E5E5E0), one muted accent (deep ink-teal #1F4E5F). Status colours only for state, never decoration: green #2E7D5B, amber #B7791F, red #B3402A. All colours live in one `tokens.css` as CSS variables. Dark mode is P2 |
| Typography | System font stack only (no external fonts, the app runs offline). Tabular numerals on every figure (`font-variant-numeric: tabular-nums`). Monospace for ids, hashes and rule codes. Scale 12, 13, 14, 16, 20, 28 px; two weights (400, 600). Sentence-case labels |
| Layout | 8 px grid, narrow left nav with text labels, content max width 1280 px, generous whitespace. Hairline 1 px borders instead of shadows. Border radius at most 4 px. No cards inside cards. The table is the primary component: dense, right-aligned numbers, sticky header, subtle row hover |
| Charts | Thin 1.5 px lines, no gradient fills, light horizontal gridlines only, direct labels instead of legends where possible, small multiples over crowded charts. Hard band drawn as a pale shaded band, breaches as small tick marks. Every Recharts default style must be overridden. Single accent plus greys |
| Copy | Plain and factual. No emojis, no exclamation marks. Units always shown (INR crore, bps, years). Empty and error states are one plain sentence. Footnote on data views: run id and day |
| Motion | Only a 120 ms transition on hover and focus. Respect `prefers-reduced-motion`. Visible focus ring; full keyboard navigation |
| State in URL | Route plus query parameters (run, client, day, filters) so any view is linkable |

### 21.3 Two signature elements (purposeful, not decorative)

1. **Rule strip:** in the Decision Explorer, each decision shows a compact horizontal strip of 15 cells, one per rule, marked pass, fail or not applicable, with headroom on hover. It makes the compliance trace readable at a glance.
2. **Integrity line:** one plain monospaced line under the page title: `0 active breaches | 0 uncured | audit chain verified | digest 9f3a...c21e | run 14, seed 1001`. No badges, no confetti.

### 21.4 Enforcement

- Build order for M9: `tokens.css`, then three base components (`DataTable`, `StatLine`, `RuleStrip`), then pages. No page-specific styling outside tokens.
- `src/ui/scripts/design-lint.mjs` runs in `make test-ui` and fails on: `linear-gradient`, `radial-gradient`, `backdrop-filter`, `box-shadow` other than none or a single 1 px hairline, `border-radius` above 4px, emoji characters, external URLs for fonts or CDNs, and any colour literal outside `tokens.css`.
- `docs/design-checklist.md` lists these rules. Rudra reviews the running UI against it before freeze; do not claim the design is done on the strength of passing lint alone.

## 22. Token and effort efficiency (binding working rules for Codex)

Goal: finish every task with the fewest tokens and the least rework, with no loss in quality.

1. **Task ledger.** At M0 create `docs/TASKS.md` from section 15: every milestone broken into checkbox tasks with ids (T-M3-04 and so on) and a header line `Progress: done/total`. Update it with one-line edits when a task closes. This is the single count of tasks implemented and completed.
2. **Compact state file.** Keep `docs/STATE.md` under 60 lines: current milestone, what is done, what is next, key file map, commands, open decisions. At the start of every task read STATE.md and TASKS.md plus only the PRD sections the task needs (by section number). Do not re-read the whole PRD. Update STATE.md at the end of each milestone.
3. **Targeted reads.** Use `rg` and open specific line ranges. Never print whole large files, lockfiles or full logs. Keep source files under 400 lines so edits touch little context.
4. **Quiet commands.** Make targets print one line per stage and a final summary; `VERBOSE=1` shows detail. Run pytest with `-q --tb=short -x`. When a command fails, look at the last 40 lines of output only.
5. **Run the smallest thing that proves the point.** While iterating, run only the relevant tests (`pytest tests/unit/compliance -q`, `--lf` for reruns). Run full `make check` once per milestone. Docker builds only at M0, M6 (timing) and M10. Fuzz, mutation and bench only at M7, M10 and when a rule changes. Hypothesis profiles: dev 50 examples, ci 200, deep 2000.
6. **Generate repetitive code from data.** Boundary tests (limit minus 1 paise, at limit, limit plus 1 paise) are table-driven from the policy file. Universe and clients come from the generator. TypeScript API types come from OpenAPI. Doc tables and benchmark numbers are rendered from artifacts.
7. **Write each file once.** Create complete files in one pass. No micro-edit chains, no rewrites for style, no speculative refactors, no polish pass beyond the acceptance criteria.
8. **Anti-thrash protocol.** Debug by reading the failing assertion, forming one hypothesis, making one minimal change. After three failed attempts on the same failure, or if a milestone passes 1.5x its time box, stop: write the diagnosis and the attempts into STATE.md, then take the simplest option in the cut order or the DECISIONS.md default. Never rewrite a whole module to fix a local bug.
9. **No tool or library exploration.** Use the dependency allowlist. Do not research alternatives or install extra tooling.
10. **Short reports.** Each milestone's closing message is at most 15 lines: what changed, one-line check results, covered IDs, tasks done/total, next milestone. Commit messages are one line. Do not restate the PRD or narrate routine steps.

## 23. Final handoff: how to run the project (mandatory last step of M10)

When all tasks are done, Codex must produce `docs/RUNBOOK.md` and then print a final message of at most 40 lines containing exactly the following. Every command listed must have been executed in a clean clone during this session; do not list a command that was not run.

1. **Status:** tasks done/total from TASKS.md; S1-S8 results quoted from the generated artifacts; anything unfinished or failing, stated plainly.
2. **Prerequisites:** Docker version, free port 8000, approximate disk and RAM.
3. **One-command run:** `make run`, the expected duration (measured), what the terminal prints, and the URL to open.
4. **Verify:** `make check`, `make test`, `make fuzz`, `make mutate`, `make bench`, `make verify-audit`, with one line each on what success looks like.
5. **Demos for the defense:** run each scenario; switch on the adversarial run; edit a limit in the policy file and rerun; tamper with the log and see detection.
6. **Custom data:** the `sentinel run` command with `--universe`, `--clients`, `--policy`, `--scenario`, `--seed`.
7. **Dev mode:** how to start backend and UI with hot reload.
8. **Troubleshooting:** Docker not running, port in use, slow first build, how to reset `runs/`.
9. **Submission steps:** `make freeze-check`, the commit SHA to submit, the `submission` tag, and the reminder not to push after the deadline.

The README run section must be the same commands as the RUNBOOK, and `make verify-readme` must pass.

## 24. Amendments to earlier sections

- **Section 0:** also follow sections 21-23. If they conflict with earlier sections, they win.
- **Section 11 and M9 acceptance:** add: `make test-ui` includes design-lint and passes; the UI matches section 21.
- **Section 15, M0:** also create TASKS.md, STATE.md and the design checklist stub. **M10:** also produce RUNBOOK.md and the final handoff message from section 23.
- **Section 16 repository layout:** add `docs/STATE.md`, `docs/TASKS.md`, `docs/RUNBOOK.md`, `docs/design-checklist.md`, `src/ui/scripts/design-lint.mjs`, `src/ui/src/styles/tokens.css`.
- **Section 20, AGENTS.md:** add: read `docs/STATE.md` and `docs/TASKS.md` first and only the needed PRD sections; follow the token-efficiency rules in section 22; follow the design rules in section 21; finish with the handoff in section 23.
- **Section 20, prompts:** the first prompt becomes: Read AGENTS.md and the PRD once. Implement M0 only, including TASKS.md and STATE.md. Run `make check`, report in at most 15 lines, and stop. Later prompts: Read docs/STATE.md and docs/TASKS.md, then only the PRD sections that M\<n> needs. Implement M\<n> following AGENTS.md and section 22. Close with at most 15 lines and stop.
