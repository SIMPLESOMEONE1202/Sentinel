# Sentinel V2 - Project Instructions

## Authority and workflow

- `docs/SIMPLIFIED_PRD.md` is the implementation source of truth. `docs/PRD.md` is retained unchanged as historical reference; where they differ, follow the simplified PRD.
- Before each task, read the relevant simplified PRD sections, `docs/IMPLEMENTATION_PLAN.md`, and applicable entries in `docs/DECISIONS.md`.
- Do not write application code until the project owner explicitly approves the plan. After approval, work on one milestone at a time and stop for direction at each milestone boundary.
- Do not add features outside the simplified PRD. Record meaningful scope or design changes in `docs/DECISIONS.md`.
- Preserve all 15 RULE-01 through RULE-15 checks and their intended protections. Simplify code and operations, never the rule outcomes.

## Product requirements

- Deliver the complete demonstration system: 50 synthetic clients, 25 synthetic instruments, P1-P5 profiles, and a deterministic 504-trading-day simulation.
- Keep five propose-only agents: Analyst, Strategist, Rebalancer, Risk Monitor, and deterministic mock/adversarial Advisor. Agents must never execute trades.
- Every trade proposal goes through the deterministic Compliance Gate. It evaluates every applicable rule and records rule ID, result (pass/fail/not applicable), observed value, limit, and explanation. A failed hard rule rejects the proposal. Only Gate-authorized signed orders may enter the ledger.
- Execute trades through the ledger with integer-paise accounting, Decimal financial values, fees, lot-size rules, cash/holding updates, and duplicate-order protection.
- Classify portfolios GREEN, AMBER, or RED; detect and record passive breaches; restrict RED accounts to risk-reducing correction; attempt cure within five trading days; record an incident if not cured.
- Keep an Auditor independent from the Gate's implementation. It recomputes portfolio integrity from ledger/source state. SQLite events use a SHA-256 hash chain; provide verification and a tamper demonstration on a database copy.
- Implement the seven named market scenarios and an adversarial mode with actual observable market/portfolio effects and rejected malicious proposals.
- Deliver exactly the five core pages: Portfolio Overview, Client Details, Compliance Decision Explorer, Simulation Control Room, and Audit and Integrity. All displayed figures come from backend responses.

## Simplicity and safety

- Use the approved stack only: Python 3.12, FastAPI, Pydantic, NumPy, PyYAML, SQLite; React, TypeScript, Vite, Recharts, and plain CSS. Avoid unnecessary dependencies and abstractions.
- One backend application, one simulation engine, one frontend. No microservices, Kubernetes, parallel-processing framework, real LLM, external market API, broker integration, or complex cryptographic framework.
- Use integer paise for money and `Decimal` for prices/ratios at domain boundaries. NumPy floating point may be used only inside the market simulation and must be converted before entering portfolio accounting, compliance, ledger, or audit code.
- Limits live in validated policy data. Do not special-case client IDs or instrument IDs in production behavior.
- The Gate fails closed on invalid inputs, calculation errors, or unknown states. Never silently ignore errors.
- Use deterministic seeded simulation and stable ordering. No network access is needed for a normal run or test.
- The Gate and Auditor may share data types, but must not import each other or share the core calculations being independently checked.

## Testing and evidence

- Write focused tests for all 15 rules and the mandatory behaviors in `docs/SIMPLIFIED_PRD.md`, including one end-to-end small simulation test.
- Never delete or weaken a test to get a passing result. Fix the implementation, or document separately why a test itself was incorrect.
- Do not build a complex mutation-testing or benchmark framework. Report only test and simulation results that were actually produced; do not invent safety or performance claims.
- Ensure tests can run offline and from Windows PowerShell. Keep PowerShell examples and scripts compatible with Windows PowerShell 5.1 unless a dependency requires PowerShell 7 and that requirement is documented.

## Windows PowerShell

- Windows PowerShell is a first-class workflow. Document commands in PowerShell syntax and provide simple scripts for setup, test, run, and audit verification so GNU Make or Bash is not required.
- Prefer `$env:NAME = 'value'`, `Join-Path`, and quoted paths. Do not rely on Bash-only environment assignments, quoting, path separators, or shell operators.

## Frontend and communication

- Use an institutional portfolio interface: off-white background, charcoal text, muted teal accents, compact financial tables, informative charts, and no decorative UI.
- All figures come from API data. Include clear loading, empty, and error states.
- At milestone completion, report changes, tests run and their actual outcomes, and any unfinished acceptance criteria. Do not begin the next milestone until instructed.
