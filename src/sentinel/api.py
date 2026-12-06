"""FastAPI read/control layer over the existing simulation and SQLite event store."""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
import hashlib
import os
from pathlib import Path
import shutil
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from sentinel.api_models import (
    AllocationItemResponse, AllocationResponse, AuditResponse, BreachListResponse,
    BreachResponse, ClientDetailsResponse, ClientListItemResponse, ClientListResponse,
    CashFlowListResponse, CashFlowResponse, DecisionListResponse, DecisionResponse, HealthResponse, HoldingResponse, MoneyView,
    NavHistoryResponse, NavPointResponse, PolicyValidationResponse, ProgressResponse,
    RiskCounts, RunItemResponse, RunListResponse, RunRequest, RunSummaryResponse,
    TamperDemoResponse, TradeListResponse, TradeResponse,
)
from sentinel.audit_store import AuditStore
from sentinel.auditor import IndependentAuditor
from sentinel.calendar import TRADING_DAYS, trading_calendar
from sentinel.config import load_policy
from sentinel.market import MarketScenario
from sentinel.models import PolicyConfiguration
from sentinel.simulation import SimulationEngine


def _money(paise: int) -> MoneyView:
    amount = int(paise)
    if amount < 0:
        raise ValueError("money response cannot represent negative paise")
    rupees, remainder = divmod(amount, 100)
    return MoneyView(paise=amount, inr=f"{rupees}.{remainder:02d}")


class RunController:
    """One in-process worker and one shared durable SQLite run/event store."""

    def __init__(self, database_path: str | Path):
        self.database_path = str(Path(database_path).expanduser().resolve())
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self.store = AuditStore(self.database_path)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sentinel-simulation")
        self._lock = threading.Lock()
        self._active_future: Future | None = None
        self._active_run_id: str | None = None

    def startup(self) -> None:
        self.store.mark_unfinished_interrupted()

    def shutdown(self) -> None:
        self.executor.shutdown(wait=True, cancel_futures=False)
        self.store.close()

    def start_run(self, request: RunRequest) -> dict:
        with self._lock:
            if self._active_future is not None and not self._active_future.done():
                raise RuntimeError(f"run {self._active_run_id} is already active")
            run_id = f"run-{uuid4().hex}"
            try:
                engine = SimulationEngine(
                    scenario=request.scenario,
                    seed=request.seed,
                    adversarial_mode=request.adversarial_mode,
                    audit_path=self.database_path,
                    run_id=run_id,
                )
                engine.audit_store.set_total_days(run_id, request.total_days)
                self.store.set_status(run_id, "queued")
            except (ValueError, ValidationError) as exc:
                raise ValueError(f"invalid run configuration: {exc}") from exc
            info = self.store.run_info(run_id)
            self._active_run_id = run_id
            self._active_future = self.executor.submit(self._execute, engine, request.total_days)
            return info

    def _execute(self, engine: SimulationEngine, total_days: int) -> None:
        self.store.set_status(engine.run_id, "running")
        try:
            result = engine.run(days=total_days)
            if result.audit_report is None or not result.audit_report.passed:
                explanation = "independent audit failed"
                if result.audit_report and result.audit_report.findings:
                    explanation += ": " + "; ".join(result.audit_report.findings[:5])
                self.store.set_status(engine.run_id, "failed", explanation)
            else:
                self.store.set_status(engine.run_id, "completed")
        except Exception as exc:
            self.store.set_status(engine.run_id, "failed", f"{type(exc).__name__}: {exc}")
        finally:
            engine.audit_store.close()


def create_app(
    database_path: str | Path | None = None,
    *,
    frontend_dist: str | Path | None = None,
    auto_start_baseline: bool = False,
    auto_start_days: int = TRADING_DAYS,
) -> FastAPI:
    configured_path = database_path or os.environ.get("SENTINEL_DB_PATH") or os.environ.get(
        "SENTINEL_DATABASE_PATH", "sentinel_runs.sqlite"
    )
    controller = RunController(configured_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        controller.startup()
        if auto_start_baseline:
            controller.start_run(RunRequest(total_days=auto_start_days))
        yield
        controller.shutdown()

    app = FastAPI(
        title="Sentinel V2 API",
        version="0.5.0",
        description="Synthetic portfolio simulation, compliance decisions, and audit verification.",
        lifespan=lifespan,
    )
    app.state.run_controller = controller

    def run_info(run_id: str) -> dict:
        info = controller.store.run_info(run_id)
        if info is None:
            raise HTTPException(status_code=404, detail=f"Run {run_id} was not found.")
        return info

    def run_item(info: dict) -> RunItemResponse:
        return RunItemResponse(
            run_id=info["run_id"], scenario=info["scenario"], seed=info["seed"],
            status=info["status"], completed_days=info["completed_days"],
            total_days=info["total_days"], error=info.get("error"),
            created_at=info.get("created_at") or "",
        )

    def initial_payload(run_id: str) -> dict:
        event = controller.store.query_events(run_id, event_type="RUN_INITIALIZED", limit=1)
        if not event:
            raise HTTPException(status_code=500, detail="Run initialization data is missing.")
        return event[0]["payload"]

    def latest_close(run_id: str) -> dict | None:
        event = controller.store.latest_event(run_id, "DAILY_CLOSE")
        return event["payload"] if event else None

    def _client_rows(run_id: str) -> tuple[list[dict], dict | None]:
        init = initial_payload(run_id)
        initial_by_id = {item["client_id"]: item for item in init["clients"]}
        close = latest_close(run_id)
        if close is None:
            rows = []
            for item in init["clients"]:
                rows.append({
                    **item,
                    "meta": {
                        "profile": item["profile"], "account_status": item["account_status"],
                        "kyc_valid": item["kyc_valid"], "profile_review_due_day": item["profile_review_due_day"],
                    },
                })
            return rows, None
        risk = {item["client_id"]: item for item in close.get("risk_assessments", [])}
        portfolios = close.get("portfolios", {})
        valuations = close.get("valuations", {})
        rows = []
        for client_id in sorted(initial_by_id):
            rows.append({
                **initial_by_id[client_id],
                "meta": close.get("clients", {}).get(client_id, {}),
                "portfolio_state": portfolios.get(client_id),
                "valuation": valuations.get(client_id),
                "risk": risk.get(client_id),
            })
        return rows, close

    def _decision(payload: dict, event_id: str | None = None) -> DecisionResponse:
        return DecisionResponse(
            decision_id=event_id or payload["proposal_id"],
            proposal_id=payload["proposal_id"], order_id=payload["order_id"],
            client_id=payload["client_id"], instrument_id=payload["instrument_id"],
            side=payload["side"], quantity=payload["quantity"], outcome=payload["outcome"],
            simulation_day=payload["simulation_day"], portfolio_version=payload["portfolio_version"],
            rejection_explanations=payload.get("rejection_explanations", []),
            rule_results=payload["rule_results"],
        )

    @app.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok", service="sentinel-v2-api")

    @app.post("/api/runs", response_model=RunItemResponse, status_code=202)
    def create_run(request: RunRequest) -> RunItemResponse:
        try:
            info = controller.start_run(request)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # The request response consistently represents the accepted queued state.
        info["status"] = "queued"
        return run_item(info)

    @app.get("/api/runs", response_model=RunListResponse)
    def list_runs(limit: int = Query(default=100, ge=1, le=500),
                  offset: int = Query(default=0, ge=0)) -> RunListResponse:
        items = [run_item(row) for row in controller.store.list_runs(limit=limit, offset=offset)]
        return RunListResponse(items=items, limit=limit, offset=offset)

    @app.get("/api/runs/{run_id}", response_model=RunItemResponse)
    def get_run(run_id: str) -> RunItemResponse:
        return run_item(run_info(run_id))

    @app.get("/api/runs/{run_id}/progress", response_model=ProgressResponse)
    def get_progress(run_id: str) -> ProgressResponse:
        info = run_info(run_id)
        ratio = Decimal(info["completed_days"]) / Decimal(max(1, info["total_days"]))
        return ProgressResponse(
            run_id=run_id, status=info["status"], completed_days=info["completed_days"],
            total_days=info["total_days"], progress_ratio=f"{ratio:.4f}", error=info.get("error"),
        )

    @app.get("/api/runs/{run_id}/summary", response_model=RunSummaryResponse)
    def get_summary(run_id: str) -> RunSummaryResponse:
        info = run_info(run_id)
        init = initial_payload(run_id)
        close = latest_close(run_id)
        clients = init["clients"]
        profile_counts: dict[str, int] = {}
        for client in clients:
            latest_meta = close.get("clients", {}).get(client["client_id"], {}) if close else {}
            profile = latest_meta.get("profile", client["profile"])
            profile_counts[profile] = profile_counts.get(profile, 0) + 1
        risk_counts = {"green": 0, "amber": 0, "red": 0}
        if close:
            for assessment in close.get("risk_assessments", []):
                key = assessment["zone"].lower()
                if key in risk_counts:
                    risk_counts[key] += 1
        fills = controller.store.query_events(run_id, event_type="FILL", limit=100000)
        decisions = controller.store.query_events(run_id, event_type="GATE_DECISION", limit=100000)
        last_breach = controller.store.latest_event(run_id, "BREACH_CLOSE")
        nav_paise = sum(close.get("nav_paise", {}).values()) if close else None
        asset_totals: dict[str, int] = {}
        if close:
            for valuation in close.get("valuations", {}).values():
                for asset_class, amount in valuation.get("allocation_paise", {}).items():
                    asset_totals[asset_class] = asset_totals.get(asset_class, 0) + amount
        open_records = last_breach["payload"].get("records", []) if last_breach else []
        decisions_by_outcome = [row["payload"].get("outcome") for row in decisions]
        return RunSummaryResponse(
            run_id=run_id, status=info["status"], scenario=info["scenario"], seed=info["seed"],
            completed_days=info["completed_days"], total_days=info["total_days"],
            client_count=len(clients), final_nav=_money(nav_paise) if nav_paise is not None else None,
            profile_distribution={"counts": profile_counts}, risk_zones=risk_counts,
            asset_allocation={key: _money(value) for key, value in sorted(asset_totals.items())},
            approved_decision_count=sum(outcome == "ACCEPTED" for outcome in decisions_by_outcome),
            executed_trade_count=len(fills),
            rejected_decision_count=sum(outcome == "REJECTED" for outcome in decisions_by_outcome),
            open_breach_count=sum(row["status"] == "OPEN" for row in open_records),
            uncured_breach_count=sum(row["incident_recorded"] for row in open_records),
        )

    @app.get("/api/runs/{run_id}/clients", response_model=ClientListResponse)
    def get_clients(run_id: str, limit: int = Query(default=100, ge=1, le=500),
                    offset: int = Query(default=0, ge=0)) -> ClientListResponse:
        run_info(run_id)
        rows, _ = _client_rows(run_id)
        output = []
        for row in rows[offset:offset + limit]:
            meta = row["meta"]
            valuation = row.get("valuation") or {}
            output.append(ClientListItemResponse(
                client_id=row["client_id"], name=row["name"], profile=meta.get("profile", row["profile"]),
                account_status=meta.get("account_status", row["account_status"]),
                kyc_valid=meta.get("kyc_valid", row["kyc_valid"]),
                profile_review_due_day=meta.get("profile_review_due_day", row["profile_review_due_day"]),
                nav=_money(valuation["nav_paise"]) if valuation else None,
                risk_zone=(row.get("risk") or {}).get("zone"),
            ))
        return ClientListResponse(items=output, limit=limit, offset=offset)

    @app.get("/api/runs/{run_id}/clients/{client_id}", response_model=ClientDetailsResponse)
    def get_client(run_id: str, client_id: str) -> ClientDetailsResponse:
        run_info(run_id)
        rows, close = _client_rows(run_id)
        row = next((item for item in rows if item["client_id"] == client_id), None)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Client {client_id} was not found in this run.")
        meta, valuation = row["meta"], row.get("valuation") or {}
        holds = [HoldingResponse(
            instrument_id=item["instrument_id"], quantity=item["quantity"],
            price=_money(item["price_paise"]), market_value=_money(item["market_value_paise"]),
            nav_weight=f"{Decimal(item['nav_weight']):.8f}",
        ) for item in valuation.get("holdings", [])]
        open_ids = [item["breach_id"] for item in (close or {}).get("open_breaches", []) if item["client_id"] == client_id]
        base = ClientListItemResponse(
            client_id=client_id, name=row["name"], profile=meta.get("profile", row["profile"]),
            account_status=meta.get("account_status", row["account_status"]),
            kyc_valid=meta.get("kyc_valid", row["kyc_valid"]),
            profile_review_due_day=meta.get("profile_review_due_day", row["profile_review_due_day"]),
            nav=_money(valuation["nav_paise"]) if valuation else None,
            risk_zone=(row.get("risk") or {}).get("zone"),
        )
        return ClientDetailsResponse(
            **base.model_dump(), cash=_money(valuation["cash_paise"]) if valuation else None,
            holdings=holds, excluded_sectors=meta.get("excluded_sectors", row.get("excluded_sectors", [])),
            excluded_issuers=meta.get("excluded_issuers", row.get("excluded_issuers", [])),
            excluded_instruments=meta.get("excluded_instruments", row.get("excluded_instruments", [])),
            open_breach_ids=open_ids,
        )

    @app.get("/api/runs/{run_id}/clients/{client_id}/nav", response_model=NavHistoryResponse)
    def get_nav(run_id: str, client_id: str) -> NavHistoryResponse:
        run_info(run_id)
        init = initial_payload(run_id)
        if client_id not in {item["client_id"] for item in init["clients"]}:
            raise HTTPException(status_code=404, detail=f"Client {client_id} was not found in this run.")
        calendar = trading_calendar(TRADING_DAYS)
        points = []
        for event in controller.store.query_events(run_id, event_type="DAILY_CLOSE", limit=504):
            day = event["simulation_day"]
            nav = event["payload"].get("nav_paise", {}).get(client_id)
            if nav is not None:
                points.append(NavPointResponse(day=day, calendar_date=calendar[day].isoformat(), nav=_money(nav)))
        return NavHistoryResponse(client_id=client_id, points=points)

    @app.get("/api/runs/{run_id}/clients/{client_id}/cash-flows", response_model=CashFlowListResponse)
    def get_cash_flows(run_id: str, client_id: str) -> CashFlowListResponse:
        run_info(run_id)
        init = initial_payload(run_id)
        if client_id not in {item["client_id"] for item in init["clients"]}:
            raise HTTPException(status_code=404, detail=f"Client {client_id} was not found in this run.")
        calendar = trading_calendar(TRADING_DAYS)
        items = []
        for event in controller.store.query_events(run_id, event_type="CASH_FLOW", limit=100000):
            payload = event["payload"]
            if payload["client_id"] != client_id:
                continue
            day = event["simulation_day"]
            items.append(CashFlowResponse(
                event_id=payload["event_id"], simulation_day=day,
                calendar_date=calendar[day].isoformat(), direction=payload["direction"],
                requested=_money(payload["requested_paise"]), applied=_money(payload["applied_paise"]),
                unpaid=_money(payload["unpaid_paise"]),
            ))
        return CashFlowListResponse(client_id=client_id, items=items)

    @app.get("/api/runs/{run_id}/clients/{client_id}/allocation", response_model=AllocationResponse)
    def get_allocation(run_id: str, client_id: str) -> AllocationResponse:
        run_info(run_id)
        close = latest_close(run_id)
        valuation = close.get("valuations", {}).get(client_id) if close else None
        if valuation is None:
            init = initial_payload(run_id)
            if client_id not in {item["client_id"] for item in init["clients"]}:
                raise HTTPException(status_code=404, detail=f"Client {client_id} was not found in this run.")
            raise HTTPException(status_code=409, detail="Portfolio valuation is not available until the first day completes.")
        return AllocationResponse(
            client_id=client_id, day=valuation["day"], nav=_money(valuation["nav_paise"]),
            allocation=[AllocationItemResponse(
                asset_class=key, value=_money(value), weight=f"{Decimal(valuation['allocation_weights'][key]):.8f}"
            ) for key, value in sorted(valuation["allocation_paise"].items())],
            holdings=[HoldingResponse(
                instrument_id=item["instrument_id"], quantity=item["quantity"],
                price=_money(item["price_paise"]), market_value=_money(item["market_value_paise"]),
                nav_weight=f"{Decimal(item['nav_weight']):.8f}",
            ) for item in valuation["holdings"]],
        )

    @app.get("/api/runs/{run_id}/clients/{client_id}/trades", response_model=TradeListResponse)
    def get_trades(run_id: str, client_id: str, limit: int = Query(default=100, ge=1, le=500),
                   offset: int = Query(default=0, ge=0)) -> TradeListResponse:
        run_info(run_id)
        init = initial_payload(run_id)
        if client_id not in {item["client_id"] for item in init["clients"]}:
            raise HTTPException(status_code=404, detail=f"Client {client_id} was not found in this run.")
        rows = controller.store.query_events(run_id, event_type="FILL", limit=limit, offset=offset)
        items = []
        for event in rows:
            fill = event["payload"]
            if fill["client_id"] == client_id:
                items.append(TradeResponse(
                    order_id=fill["order_id"], proposal_id=fill["proposal_id"], client_id=client_id,
                    instrument_id=fill["instrument_id"], side=fill["side"], quantity=fill["quantity"],
                    execution_price=_money(fill["execution_price_paise"]),
                    gross_notional=_money(fill["gross_notional_paise"]), fee=_money(fill["fee_paise"]),
                    simulation_day=fill["simulation_day"], portfolio_version_after=fill["portfolio_version_after"],
                ))
        return TradeListResponse(items=items, limit=limit, offset=offset)

    @app.get("/api/runs/{run_id}/decisions", response_model=DecisionListResponse)
    def get_decisions(run_id: str, limit: int = Query(default=100, ge=1, le=500),
                      offset: int = Query(default=0, ge=0)) -> DecisionListResponse:
        run_info(run_id)
        rows = controller.store.query_events(run_id, event_type="GATE_DECISION", limit=limit, offset=offset)
        return DecisionListResponse(items=[_decision(item["payload"], item["event_id"]) for item in rows],
                                    limit=limit, offset=offset)

    @app.get("/api/runs/{run_id}/decisions/{decision_id}", response_model=DecisionResponse)
    def get_decision(run_id: str, decision_id: str) -> DecisionResponse:
        run_info(run_id)
        # The decision identifier may be its proposal ID or its persisted event ID.
        for event in controller.store.query_events(run_id, event_type="GATE_DECISION", limit=100000):
            payload = event["payload"]
            if decision_id in {payload["proposal_id"], event["event_id"]}:
                return _decision(payload, event["event_id"])
        raise HTTPException(status_code=404, detail=f"Decision {decision_id} was not found.")

    @app.get("/api/runs/{run_id}/breaches", response_model=BreachListResponse)
    def get_breaches(run_id: str) -> BreachListResponse:
        run_info(run_id)
        event = controller.store.latest_event(run_id, "BREACH_CLOSE")
        if event is None:
            return BreachListResponse(items=[], incidents=[])
        payload = event["payload"]
        return BreachListResponse(
            items=[BreachResponse(**item) for item in payload.get("records", [])],
            incidents=payload.get("incidents", []),
        )

    def _audit_response(run_id: str, report: dict | None = None) -> AuditResponse:
        info = run_info(run_id)
        verification = controller.store.verify_chain(run_id)
        audit_event = controller.store.latest_event(run_id, "AUDIT_RESULT")
        audit = report or (audit_event["payload"] if audit_event else None)
        limitations = (audit or {}).get("limitations", [])
        return AuditResponse(
            run_id=run_id, integrity=verification, independent_audit=audit,
            run_status=info["status"], completed_days=info["completed_days"],
            total_days=info["total_days"], limitations=limitations, chain_head=info["last_hash"],
        )

    @app.get("/api/runs/{run_id}/audit", response_model=AuditResponse)
    def get_audit(run_id: str) -> AuditResponse:
        run_info(run_id)
        return _audit_response(run_id)

    @app.post("/api/runs/{run_id}/audit/verify", response_model=AuditResponse)
    def verify_audit(run_id: str) -> AuditResponse:
        run_info(run_id)
        events = controller.store.query_events(run_id, event_type="RUN_INITIALIZED", limit=1)
        if not events:
            raise HTTPException(status_code=500, detail="Run initialization data is missing.")
        seed = events[0]["payload"]["seed"]
        secret = hashlib.sha256(f"sentinel-v2-demo-run:{run_id}:{seed}".encode("utf-8")).digest()
        report = IndependentAuditor().audit(controller.store, run_id, signing_secret=secret)
        return _audit_response(run_id, report.model_dump(mode="json"))

    @app.post("/api/runs/{run_id}/audit/tamper-demo", response_model=TamperDemoResponse)
    def tamper_demo(run_id: str) -> TamperDemoResponse:
        run_info(run_id)
        original = controller.store.verify_chain(run_id)
        copy_path = None
        try:
            copy_path, result = controller.store.tamper_copy(run_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        finally:
            # tamper_copy creates this unique sibling directory for this request only.
            if copy_path is not None:
                shutil.rmtree(copy_path.parent, ignore_errors=True)
        return TamperDemoResponse(
            run_id=run_id, original_integrity_valid=original.valid,
            tamper_detected=not result.valid,
            first_invalid_sequence=result.first_invalid_sequence,
            first_invalid_event_id=result.first_invalid_event_id,
            explanation=result.explanation, original_unchanged=controller.store.verify_chain(run_id).valid == original.valid,
        )

    @app.get("/api/policy", response_model=PolicyConfiguration)
    def get_policy() -> PolicyConfiguration:
        return load_policy()

    @app.post("/api/policy/validate", response_model=PolicyValidationResponse)
    def validate_policy(payload: dict) -> PolicyValidationResponse:
        try:
            policy = PolicyConfiguration.model_validate(payload)
        except ValidationError as exc:
            return PolicyValidationResponse(valid=False, errors=exc.errors(include_url=False))
        return PolicyValidationResponse(valid=True, policy=policy, errors=[])

    ui_dist = Path(frontend_dist) if frontend_dist is not None else Path(__file__).resolve().parent.parent / "ui" / "dist"
    ui_index = ui_dist / "index.html"
    assets_dir = ui_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="ui-assets")

    @app.get("/", include_in_schema=False)
    def frontend_home():
        if ui_index.is_file():
            return FileResponse(ui_index)
        return HTMLResponse(
            "<h1>Sentinel frontend is not built.</h1>"
            "<p>From the repository root, run "
            "<code>powershell -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\build-frontend.ps1</code>, "
            "then restart the API.</p>",
            status_code=503,
        )

    @app.get("/{frontend_path:path}", include_in_schema=False)
    def frontend_route(frontend_path: str):
        if frontend_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API route was not found.")
        if ui_index.is_file():
            return FileResponse(ui_index)
        return HTMLResponse(
            "<h1>Sentinel frontend is not built.</h1>"
            "<p>Build the Vite application with "
            "<code>powershell -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\build-frontend.ps1</code>.</p>",
            status_code=503,
        )

    return app
