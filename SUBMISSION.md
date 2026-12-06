# Yubi Engineering Campus Challenge — Sentinel V2

**Problem Number & Title:** Problem 5 – Compliance-by-Construction Autonomous Portfolio Management

**Candidate Name:** Rudra Raj Krishna

**Institution & Roll Identifier:** Vellore Institute of Technology Chennai | 23BRS1272

**GitHub Repository Link:** https://github.com/SIMPLESOMEONE1202/Sentinel

**Target Commit Hash:** `873ab57d443b740cc06f7592b2fecc62343c6616`
## Problem Definition

Autonomous portfolio proposals must respect client, market, liquidity, and account-state constraints as conditions change. Sentinel demonstrates deterministic controls and independent replay using synthetic data; it is not an investment or trading service.

## Solution Approach

Sentinel simulates 50 clients, 25 instruments, five profiles, and 504 trading days. Five agents only propose actions. The deterministic Compliance Gate evaluates RULE-01 through RULE-15; only authorized signed orders reach the ledger. Seven scenarios and adversarial proposals are supported. A risk monitor may propose a breach correction, but it still passes normal Gate and execution checks.

## UI Design

The React dashboard has five pages: Portfolio Overview, Client Details, Compliance Decision Explorer, Simulation Control Room, and Audit and Integrity. FastAPI supplies figures. The interactive launcher opens `http://127.0.0.1:8000`, and the dashboard polls stored progress.

## System Architecture & Technical Approach

One Python 3.12/FastAPI application runs a single in-process worker and stores events in SQLite with a SHA-256 chain. YAML synthetic data and policies are validated. Money uses integer paise; domain ratios use Decimal; NumPy floats are confined to market simulation. An independent Auditor replays cash, holdings, NAV, fees, fills, lot validity, and compliance state. The UI uses React, TypeScript, Vite, and Recharts.

**Clean-checkout setup (commands from README.md):**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r .\requirements.lock
.\.venv\Scripts\python.exe -m pip install --disable-pip-version-check --no-deps --no-build-isolation -e .
Push-Location .\src\ui
npm.cmd ci
Pop-Location
```

**Interactive application (builds the UI, starts FastAPI, and automatically starts a new baseline run):**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run.ps1
```

**Automated two-day sample demonstration (separate from the interactive launcher):**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\submission-demo.ps1
```

## Invariants, Concurrency & Edge Conditions

Agents cannot execute trades. Authorization, cash/holding bounds, lot sizes, portfolio versions, and duplicate checks protect the serial ledger. Zero NAV with zero exposure has zero ratios; nonzero exposure at zero NAV remains an error. C-046 withdrawals exposed this case. Gate and Auditor calculations were corrected separately; `test_zero_nav_account_keeps_zero_exposures_and_audits` passed. A later automatic run reached day 504 but failed to record its final audit (`OperationalError: database is locked`); it has no `AUDIT_RESULT` and is not a pass.

## Empirical Benchmarks & Performance Metrics

Historical acceptance run `m7-full-baseline-fixed` (baseline, seed `20270104`) completed 504/504 days for 50 clients and 25 instruments. Its record has 213,616 chained events, 129 fills, and INR 5,880.89 fees. Independent audit passed for 50 clients with zero findings; the chain verified. Database size was 871,665,664 bytes (831.4 MiB). Runtime was about 40 minutes 10 seconds from persisted creation/final-write timestamps, not a stopwatch. The separate latest automatic run was `running`, 128/504, with no audit result at last inspection; it is not counted as a pass. Frontend tests: 9 passed; TypeScript and build passed. Backend tests previously: 50 passed.

## Trade-Off Analysis & Scalability Limits

SQLite, sequential processing, and full event payloads simplify replay but limit throughput and increase storage. Linear extrapolation from the historical run estimates 10× clients at 2.14 million events, 8.7 GB, and 6 hours 40 minutes; these are not measurements. More instruments add work. Profile before optimizing: stream replay, reduce repeated JSON work, add indexes and pagination, and batch writes without changing event order.

## AI Assistance Audit Log

OpenAI Codex assisted with implementation, debugging, testing, and drafting; no AI model runs in Sentinel. An AI-generated refresh key included `completed_days`, remounting Audit daily and repeatedly verifying the full chain during writes. The first automatic full run then failed to record its audit with `database is locked`. The key now changes only by page, run, or status; Audit loading waits until a run ends, and the launcher suppresses per-request logs to avoid terminal backpressure. UI tests, typecheck, and build passed. The full rerun remains in progress, so successful full-run audit is unverified.
