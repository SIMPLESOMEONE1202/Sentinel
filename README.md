# Sentinel V2

Sentinel V2 is a deterministic synthetic portfolio oversight simulation. It demonstrates how proposal-only agents, a deterministic Compliance Gate, a checked trade ledger, and an independent Auditor can work together across 50 synthetic portfolios, 25 instruments, and 504 trading days.

**This is a demonstration system, not a real-money trading platform, broker, investment service, or source of investment advice.** It has no real clients, broker connection, external market feed, or real LLM.

## Problem and approach

Portfolio rules are easy to describe but difficult to enforce consistently when market events, account restrictions, cash flows, and simultaneous proposals interact. Sentinel makes those interactions inspectable: agents can propose but cannot execute, every proposal receives a recorded rule trace, and only a Gate-authorized order can reach the ledger.

The simulation uses synthetic INR data, seeded market movements, validated YAML policy and event fixtures, and a stable daily event order. It records outcomes in SQLite and provides a separate replay audit and SHA-256 event-chain verification.

## Key features

- **Five deterministic proposal agents:** Analyst, Strategist, Rebalancer, Risk Monitor, and a mock/adversarial Advisor. They produce analysis, alerts, or proposals; they never execute trades.
- **Fifteen Compliance Gate checks:**
  1. `RULE-01` Account eligibility, KYC, and profile review.
  2. `RULE-02` Order sanity, lot size, minimum ticket, price collar, and holdings.
  3. `RULE-03` Cash adequacy, reserve, and near-term withdrawals.
  4. `RULE-04` Product suitability.
  5. `RULE-05` Global and client restrictions.
  6. `RULE-06` Minimum credit rating.
  7. `RULE-07` Asset-class bands and BUY headroom.
  8. `RULE-08` Issuer exposure cap.
  9. `RULE-09` Instrument exposure cap.
  10. `RULE-10` Sector exposure cap.
  11. `RULE-11` Debt duration cap.
  12. `RULE-12` Participation and five-day liquidatability.
  13. `RULE-13` Churn, opposite-side lockout, and fee budget.
  14. `RULE-14` Order uniqueness, portfolio version, and simulation day freshness.
  15. `RULE-15` Remaining market capacity.
- **GREEN, AMBER, and RED risk zones:** Passive breaches are tracked independently with cure deadlines and incidents for uncured breaches. RED accounts are restricted to risk-reducing corrections, which still pass the normal Gate and ledger checks.
- **Authorized ledger execution:** Integer-paise cash accounting, Decimal financial calculations, configurable fees/spreads/impact, lot-size enforcement, no short positions, no negative cash, and duplicate-order protection.
- **Independent audit:** Replays initial state, cash flows, market marks, and signed fills; checks cash, holdings, NAV, fees, lot sizes, portfolio versions, and hard portfolio limits. It does not import Compliance Gate rule functions.
- **Tamper-evident event history:** Ordered SQLite events are chained with SHA-256. The tamper demonstration changes a temporary copy and verifies the source database remains intact.
- **Seven market scenarios:** Baseline, Rate shock, Equity crash, Credit event, Liquidity crunch, Restricted-list shock, and Combined stress.
- **Adversarial mode:** Adds deterministic malicious proposals and demonstrates their rejection by the same Compliance Gate.
- **Five API-backed dashboard pages:** Portfolio Overview, Client Details, Compliance Decision Explorer, Simulation Control Room, and Audit and Integrity.

## Architecture

The application is one FastAPI backend, one sequential simulation engine, one SQLite store, and one React frontend. Simulation runs use a single in-process background executor with persisted status and completed-day counters.

```mermaid
flowchart LR
    UI[React dashboard<br/>five pages] --> API[FastAPI]
    API --> RUN[Run controller<br/>single in-process worker]
    RUN --> SIM[Daily simulation engine]
    SIM --> AGENTS[Five proposal agents]
    AGENTS --> GATE[Compliance Gate<br/>RULE-01 to RULE-15]
    GATE -->|authorized signed order| LEDGER[Single-writer ledger]
    GATE --> STORE[(SQLite events<br/>SHA-256 chain)]
    LEDGER --> STORE
    SIM --> STORE
    STORE --> AUDITOR[Independent replay Auditor]
    AUDITOR --> STORE
    API --> UI
```

### Technology

- Python 3.12, FastAPI, Pydantic, NumPy, PyYAML, and SQLite.
- React, TypeScript, Vite, Recharts, and plain CSS.
- pytest for backend/API/E2E tests; Vitest and React Testing Library for frontend tests.
- No Redis, Celery, external market APIs, broker integration, distributed workers, or external service dependency is needed for a normal local run or test.

## Project layout

```text
.
├── docs/                    # Approved requirements, architecture, decisions, and plan
├── scripts/                 # PowerShell setup, test, run, build, and audit commands
├── src/
│   ├── sentinel/             # Models, fixtures, simulation, agents, Gate, ledger, audit, API
│   │   ├── compliance/       # Gate calculations and RULE-01 through RULE-15
│   │   └── data/             # Synthetic clients, instruments, events, and policies (YAML)
│   └── ui/                   # React/TypeScript dashboard and npm lockfile
└── tests/
    ├── backend/unit/
    ├── backend/api/
    └── e2e/
```

`docs/SIMPLIFIED_PRD.md` is the implementation source of truth. `docs/PRD.md` is retained as the historical original.

## Setup on Windows PowerShell

Install Python 3.12 and Node.js with npm. From a clean checkout, run from the repository root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r .\requirements.lock
.\.venv\Scripts\python.exe -m pip install --disable-pip-version-check --no-deps --no-build-isolation -e .
Push-Location .\src\ui
npm.cmd ci
Pop-Location
```

`requirements.lock` pins the Python 3.12 runtime and test dependencies, including transitive packages and the setuptools build backend. Install it before installing the editable project with `--no-build-isolation` so the locked setuptools version builds the package. `src/ui/package-lock.json` records the exact frontend dependency tree and integrity hashes; use `npm ci`, not `npm install`, to reproduce it. `scripts/setup.ps1` performs the Python commands above; frontend dependencies are installed separately with `npm ci` in `src/ui`. Initial installation requires access to the configured package registries. Normal simulation and tests use synthetic local data and do not need network access.

The lockfile install was verified in a new Python 3.12.10 environment with pip 25.0.1. The frontend lock was verified with Node.js 22.8.0 and npm 10.8.2. The latest backend test run reported 50 passed and the frontend test run reported 9 passed; TypeScript checking and the production build passed. `npm ci` reported 0 vulnerabilities. The production build emits a non-failing large-chunk advisory.

When adding or changing Python dependencies, update `pyproject.toml`, regenerate `requirements.lock` from a validated Python 3.12 environment, and verify a clean locked install before committing. Do not edit transitive pins without resolving and testing the full environment.

## Tests and production build

Run backend unit, API, and end-to-end tests:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\test.ps1
```

Run frontend tests and TypeScript validation:

```powershell
Push-Location .\src\ui
npm.cmd test
npm.cmd run typecheck
Pop-Location
```

Build the production frontend bundle served by FastAPI:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build-frontend.ps1
```

## Run Sentinel

### Interactive application

Prerequisites: Windows PowerShell, Python 3.12 with the backend dependencies installed from `requirements.lock` (see Setup above), and Node.js/npm. The launcher installs frontend dependencies with `npm ci` if needed, builds the React production bundle, then starts FastAPI. From the repository root, run this single line:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run.ps1
```

On each launcher start, FastAPI creates exactly one new 504-day baseline run through the run controller; it does not resume or duplicate a prior run. The launcher opens the dashboard in your default browser when the API is ready. The React dashboard polls stored run status and refreshes the selected page as completed-day counts change. The dashboard is served at [http://127.0.0.1:8000](http://127.0.0.1:8000), and the API health endpoint is [http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health). FastAPI remains running after the simulation completes; press Ctrl+C in the PowerShell window to stop it.

### Automated submission demonstration

The evaluation script runs a two-day sample, verifies the audit, and shuts down automatically. It is separate from the interactive launcher above:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\submission-demo.ps1
```

The API reference is at `http://127.0.0.1:8000/docs`. To choose a local SQLite run database:

```powershell
$env:SENTINEL_DB_PATH = (Join-Path (Get-Location) 'sentinel_runs.sqlite')
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run.ps1
```

For frontend development, run the API in one PowerShell window and the Vite server in another:

```powershell
Push-Location .\src\ui
npm.cmd run dev
Pop-Location
```

The standard dashboard run uses all 504 trading days. The API supports a shorter day count for smoke tests. Progress is reported from persisted SQLite status and completed-day counters.

## Dashboard pages

1. **Portfolio Overview** — aggregate NAV, risk zones, allocation, activity, and client selection.
2. **Client Details** — profile and status, NAV history, holdings, allocation, cash flows, trades, and breaches.
3. **Compliance Decision Explorer** — searchable decisions and their complete 15-rule outcomes and explanations.
4. **Simulation Control Room** — scenario, seed, adversarial mode, run controls, and persisted progress.
5. **Audit and Integrity** — independent audit findings, chain verification, and copy-only tamper demonstration.

Displayed financial figures and compliance outcomes come from API responses; the frontend does not manufacture portfolio totals.

## Audit verification on PowerShell

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\audit.ps1 -Database .\sentinel_runs.sqlite -RunId <run-id>
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\audit.ps1 -Database .\sentinel_runs.sqlite -RunId <run-id> -TamperCopy
```

The demonstration signing key is derived deterministically from run inputs and is only a Gate-to-ledger example; it is not a production secret-management design.

## Known limitations

- The Auditor checks signed fill replay and hard portfolio state and validates all recorded rule traces. It cannot independently recalculate each historical proposal rule because the complete proposal context is not persisted; the API reports this limitation.
- Synthetic data and market scenarios are illustrative, not forecasts or investment advice.
- The Vite production bundle emits a chunk-size advisory due to the charting dependency; the build succeeds.
- A full 50-client, 504-day run creates a substantially larger SQLite event store than a test run and takes materially longer than a short API smoke test.
