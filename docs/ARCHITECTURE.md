# Sentinel V2 Simplified Architecture

This describes the approved design in `docs/SIMPLIFIED_PRD.md`. It is one local application, not a distributed system. Milestones 1 through 6 implement the deterministic simulation, proposal pipeline, serial signed execution, SQLite event chain, independent replay audit, FastAPI backend, and React dashboard.

## Component flow

```mermaid
flowchart LR
    UI[React dashboard<br/>5 pages] --> API[FastAPI application]
    API --> CTRL[Run controller]
    CTRL --> WORKER[In-process executor<br/>one simulation at a time]
    WORKER --> ORCH[Daily orchestrator]
    ORCH --> EVENTS[Configured synthetic events]
    ORCH --> MARKET[Deterministic market engine<br/>7 scenarios]
    ORCH --> AGENTS[Five propose-only agents]
    AGENTS --> PROPOSALS[Trade proposals]
    PROPOSALS --> GATE[Compliance Gate<br/>RULE-01 to RULE-15]
    GATE -->|rejected + full trace| DB[(SQLite run store)]
    GATE -->|signed approval| LEDGER[Ledger<br/>single writer]
    LEDGER --> DB
    DB --> AUDITOR[Independent replay Auditor]
    AUDITOR --> DB
    API -->|stored status, progress and results| UI
```

## Exact daily pipeline

All scenarios share the sequence below. The selected scenario changes inputs, not ordering. Day indices are 0..503; process events and proposals in stable ID order.

1. Advance the simulation clock; apply day-specific client/profile/KYC/restriction/onboarding and scenario event configuration.
2. Apply scheduled deposits and withdrawals; reject and record a withdrawal that cannot be paid without negative cash.
3. Advance seeded prices, ratings/rates, and capacity using the base movement plus the selected scenario overlay.
4. Value accounts and persist a pre-trade snapshot.
5. Detect/open/update/resolve passive breaches from the current portfolio state.
6. Assign GREEN/AMBER/RED. RED takes precedence.
7. Run Analyst, Strategist, Risk Monitor, Rebalancer, and optional mock/adversarial Advisor on immutable state; gather proposals.
8. Sort proposals by client and proposal ID; Gate checks all applicable rules and records traces.
9. Ledger verifies signed authorization, version/day, duplicate key, cash/holdings, lot size, and remaining capacity before each serial execution.
10. Revalue, run independent audit, update breach resolution/deadlines, append ordered hash-chain events, persist end-of-day snapshot and progress count.

Trade pricing uses the day's reference price with configured spread/impact and fees. Buys and sells never bypass the Gate or ledger validation, including cure trades.

Execution uses a small deterministic impact estimate: `impact_rate = min(1%, reference_notional / daily_instrument_capacity * 1%)`. BUY price rounds up and SELL price rounds down to integer paise after spread plus impact; fees round up from executed gross notional. The daily executable capacity is the configured participation fraction of market capacity and is reduced after each fill.

## Run progress

FastAPI creates a SQLite run row (`queued`, `completed_days=0`, configured `total_days`) and submits work to one in-process single-thread executor. The worker changes status to `running`, persists progress after each completed day, then records `completed` or `failed`. Only one run is active; another run request receives a conflict. API progress comes from stored status/day counters. An unfinished run discovered after an application restart is marked failed/interrupted; no resume behavior is implied. Set `SENTINEL_DB_PATH` to choose the file-backed database; the default is `sentinel_runs.sqlite` in the working directory. `scripts/run.ps1` starts `sentinel.main:app` with Uvicorn.

## Data ownership and boundaries

| Component | Reads | Writes / authority |
| --- | --- | --- |
| Synthetic event configuration | Client IDs as data, trading-day indices, cash-flow amounts, status changes | Scheduled inputs only; no client-specific business logic |
| Market engine | Seed, instruments, scenario | Daily synthetic prices/rates/capacity and scenario events |
| Agents | Market and immutable portfolio/client/policy snapshots | Trade proposals and risk alerts only |
| Compliance Gate | Proposal, policy, current account/market state | Decision trace; signed approval for a passing proposal |
| Ledger | Signed approval and execution inputs | Only component that mutates cash and holdings; writes fills and accounting events |
| Auditor | Initial state, ordered event log, policy | Independent replay and findings; no portfolio mutation and no Gate imports |
| FastAPI | Run controller and persisted read models | Starts a run and serves validated data/progress; no direct agent execution access |
| React UI | API responses | User selections and run-control requests only; no fabricated financial values |

## Storage and integrity

SQLite stores run status/day counters, initial state, market marks, proposals, per-rule decisions, fills, fees, cash flows, breach lifecycle records, snapshots, and audit events. Each audit event contains canonical payload data, its sequence number, prior hash, and SHA-256 chain hash. The verification endpoint reports the first invalid event. Tampering is demonstrated against a temporary database copy.

The Auditor replays source events in strict sequence order from the initial portfolio state. It recomputes cash, holdings, NAV, fees, lot validity, authorization/idempotency, and hard portfolio compliance state for every daily close (RULE-07 through RULE-12). It verifies each persisted decision contains exactly one result for all RULE-01 through RULE-15, has recognized result statuses, and that accepted/rejected outcomes agree with failed traces. Historical rule traces are not re-evaluated rule-by-rule because the complete historical proposal context is not persisted; the audit response states this limitation. The Auditor has no Compliance Gate imports. It uses recorded market marks, not cached account snapshots or rerun market randomness. A mismatch fails verification and does not repair the original data.

The ledger verifies a compact HMAC-SHA256 authorization over canonical order data. Its signing key is not available to agents or the UI. This is a small Gate-to-ledger check, not a general cryptographic framework.

## Windows workflow

Local setup, tests, simulation, and audit verification use PowerShell scripts compatible with Windows PowerShell 5.1 where dependencies permit. No Bash, GNU Make, external database, network service, or external market source is required for routine local work.

The Vite production build in `src/ui/dist` is served by FastAPI, including direct navigation to the five dashboard routes. The development server proxies `/api` to the local backend. UI values are read from validated API responses; the frontend does not calculate portfolio totals or compliance outcomes.
