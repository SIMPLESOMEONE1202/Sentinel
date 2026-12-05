# Sentinel V2 Demonstration Guide

## Introduction and problem

Sentinel demonstrates how portfolio-management automation can keep proposal generation separate from authorization and execution. The synthetic system is designed to make each decision inspectable: agents propose, the Compliance Gate checks, the ledger executes only a signed approval, and the Auditor reconstructs the recorded result.

## System architecture

One FastAPI application serves the API and the built React dashboard. A single in-process worker runs the seeded simulation; SQLite stores run progress and ordered, SHA-256 chained events. The backend owns all portfolio figures shown by the five dashboard pages.

## Five agents and the Compliance Gate

- Analyst summarizes the day's market state.
- Strategist suggests profile-based targets.
- Rebalancer proposes portfolio adjustments.
- Risk Monitor classifies risk zones and proposes risk-reducing corrections.
- Advisor emits deterministic mock ideas and optional scripted adversarial proposals.

All agents only propose. The Compliance Gate evaluates all 15 RULE-01 through RULE-15 checks that apply to an order and records the observed value, limit, result, and explanation. Any failed hard rule rejects the proposal. Only its signed authorization may pass to the ledger.

## Ledger, risk zones, and breach management

The ledger serially rechecks authorization and accounting invariants before each fill, then updates integer-paise cash and holdings and records fees. The Risk Monitor classifies portfolios GREEN, AMBER, or RED. Passive breaches are tracked independently with cure deadlines; corrective proposals return through the same Compliance Gate and ledger path. An overdue unresolved breach is recorded as an incident.

## Scenarios and integrity

The seven market scenarios are Baseline, Rate Shock, Equity Crash, Credit Event, Liquidity Crunch, Restricted-list Shock, and Combined Stress. Adversarial mode is a separate option. Synthetic scenario events change market inputs while preserving the same daily processing order.

The Auditor replays source events and signed fills independently from Compliance Gate logic, checks balances and hard portfolio state, then verifies the event hash chain. The tamper demonstration changes a temporary database copy and checks that the modified copy fails chain validation while the original remains intact. It does not independently recalculate every historical proposal rule; see `docs/ARCHITECTURE.md` for that limitation.

## PowerShell setup and launch

From the repository root, install, test, build, and launch:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1
Push-Location .\src\ui
npm.cmd ci
npm.cmd test
npm.cmd run typecheck
Pop-Location
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\test.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build-frontend.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run.ps1
```

Open `http://127.0.0.1:8000`; the OpenAPI interface is at `http://127.0.0.1:8000/docs`.

For a short API smoke run before the full dashboard demonstration:

```powershell
$body = @{ scenario = 'baseline'; seed = 20270104; adversarial_mode = $false; total_days = 5 } | ConvertTo-Json
$run = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/runs' -ContentType 'application/json' -Body $body
$runId = $run.run_id
do {
    Start-Sleep -Seconds 1
    $progress = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/runs/$runId/progress"
    $progress | Select-Object status, completed_days, total_days
} while ($progress.status -in @('queued', 'running'))
```

## Suggested live walkthrough

1. Introduce the synthetic use case and the agents-propose / Gate-authorizes / ledger-executes safety boundary.
2. In Simulation Control Room, select Baseline, set a fixed seed, and start a run. Show stored progress.
3. Open Portfolio Overview; navigate to a client and inspect profile, risk zone, NAV, holdings, cash flows, trades, and breaches.
4. Open Compliance Decision Explorer; select a rejected proposal and walk through its rule outcomes and explanations.
5. Start a separate run with adversarial mode enabled and show that malicious proposals receive normal Gate decisions and are rejected.
6. Repeat scenario runs for Rate Shock, Equity Crash, Credit Event, Liquidity Crunch, Restricted-list Shock, and Combined Stress; relate the recorded market events and changed outputs to the selected scenario.
7. Open Audit and Integrity, run verification, and show the independent audit findings and hash-chain status.
8. Run the tamper demonstration, show detection on the copy, then confirm the original chain remains valid.

Use the configured default 504-day horizon for the standard demonstration. The small API run is only a smoke check and should not be presented as the full-scale result.
