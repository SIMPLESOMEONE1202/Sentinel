from __future__ import annotations

import threading
import time
import shutil
import tempfile
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from sentinel.api import create_app
from sentinel.simulation import SimulationEngine


@pytest.fixture
def api_dir():
    root = Path(tempfile.mkdtemp(prefix="api-test-", dir=Path.cwd() / ".test-tmp"))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _wait_for(client: TestClient, run_id: str, expected: str = "completed") -> dict:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        response = client.get(f"/api/runs/{run_id}/progress")
        assert response.status_code == 200
        state = response.json()
        if state["status"] in {"completed", "failed"}:
            assert state["status"] == expected, state
            return state
        time.sleep(0.02)
    raise AssertionError("simulation did not finish within 30 seconds")


def test_run_read_endpoints_and_audit(api_dir):
    app = create_app(api_dir / "api.sqlite")
    with TestClient(app) as client:
        assert client.get("/api/health").json()["status"] == "ok"
        assert client.get("/api/policy").status_code == 200
        policy = client.get("/api/policy").json()
        assert client.post("/api/policy/validate", json=policy).json()["valid"] is True
        assert client.post("/api/policy/validate", json={}).json()["valid"] is False
        assert client.post("/api/runs", json={"total_days": 0}).status_code == 422

        created = client.post("/api/runs", json={"total_days": 1, "seed": 127})
        assert created.status_code == 202
        run_id = created.json()["run_id"]
        assert created.json()["status"] == "queued"
        progress = _wait_for(client, run_id)
        assert progress["completed_days"] == progress["total_days"] == 1
        assert client.get(f"/api/runs/{run_id}").json()["status"] == "completed"
        assert client.get("/api/runs").json()["items"][0]["run_id"] == run_id

        summary = client.get(f"/api/runs/{run_id}/summary").json()
        assert summary["client_count"] == 50
        assert summary["asset_allocation"]
        assert summary["approved_decision_count"] >= 0
        clients = client.get(f"/api/runs/{run_id}/clients").json()["items"]
        assert len(clients) == 50
        client_id = clients[0]["client_id"]
        assert client.get(f"/api/runs/{run_id}/clients/{client_id}").status_code == 200
        assert len(client.get(f"/api/runs/{run_id}/clients/{client_id}/nav").json()["points"]) == 1
        assert client.get(f"/api/runs/{run_id}/clients/{client_id}/cash-flows").json()["items"] == []
        assert client.get(f"/api/runs/{run_id}/clients/{client_id}/allocation").status_code == 200
        assert client.get(f"/api/runs/{run_id}/clients/{client_id}/trades").status_code == 200
        assert client.get(f"/api/runs/{run_id}/decisions").status_code == 200
        assert client.get(f"/api/runs/{run_id}/breaches").status_code == 200
        audit = client.post(f"/api/runs/{run_id}/audit/verify").json()
        assert audit["integrity"]["valid"] is True
        assert audit["independent_audit"]["passed"] is True
        assert audit["limitations"]
        tamper = client.post(f"/api/runs/{run_id}/audit/tamper-demo").json()
        assert tamper["tamper_detected"] is True
        assert tamper["original_unchanged"] is True


def test_run_history_survives_application_restart(api_dir):
    path = api_dir / "persist.sqlite"
    first = create_app(path)
    with TestClient(first) as client:
        run_id = client.post("/api/runs", json={"total_days": 1}).json()["run_id"]
        _wait_for(client, run_id)
    second = create_app(path)
    with TestClient(second) as client:
        assert client.get(f"/api/runs/{run_id}").json()["status"] == "completed"
        assert client.get(f"/api/runs/{run_id}/audit").json()["integrity"]["valid"] is True


def test_launcher_autostarts_exactly_one_fresh_baseline(api_dir, monkeypatch):
    started = []

    class PassedAudit:
        passed = True
        findings = ()

    class CompletedRun:
        audit_report = PassedAudit()

    def complete_immediately(self, days):
        started.append((self.run_id, days))
        return CompletedRun()

    monkeypatch.setattr(SimulationEngine, "run", complete_immediately)
    app = create_app(api_dir / "launcher.sqlite", auto_start_baseline=True)
    with TestClient(app) as client:
        runs = client.get("/api/runs").json()["items"]
        assert len(runs) == 1
        run = runs[0]
        assert run["scenario"] == "baseline"
        assert run["seed"] == 20270104
        assert run["total_days"] == 504
        assert run["status"] in {"queued", "running", "completed"}

        _wait_for(client, run["run_id"])
        assert len(client.get("/api/runs").json()["items"]) == 1
        assert started == [(run["run_id"], 504)]


def test_only_one_run_can_be_active(api_dir, monkeypatch):
    entered = threading.Event()
    release = threading.Event()

    def blocked_run(self, days):
        entered.set()
        assert release.wait(5)
        return type("Result", (), {"audit_report": type("Audit", (), {"passed": True, "findings": ()})()})()

    monkeypatch.setattr("sentinel.api.SimulationEngine.run", blocked_run)
    app = create_app(api_dir / "lock.sqlite")
    with TestClient(app) as client:
        first = client.post("/api/runs", json={"total_days": 1})
        assert first.status_code == 202
        assert entered.wait(5)
        second = client.post("/api/runs", json={"total_days": 1})
        assert second.status_code == 409
        release.set()
        _wait_for(client, first.json()["run_id"])


def test_unfinished_run_is_marked_interrupted_on_restart(api_dir):
    path = api_dir / "interrupted.sqlite"
    app = create_app(path)
    controller = app.state.run_controller
    controller.store.create_run("unfinished", initial_clients=[], instruments=[], policy={}, scenario="baseline", seed=1)
    controller.store.set_status("unfinished", "running")
    controller.shutdown()

    restarted = create_app(path)
    with TestClient(restarted) as client:
        run = client.get("/api/runs/unfinished").json()
        assert run["status"] == "failed"
        assert run["error"] == "interrupted by application restart"


def test_missing_frontend_build_has_clear_development_response(api_dir):
    app = create_app(api_dir / "frontend-message.sqlite", frontend_dist=api_dir / "no-build")
    with TestClient(app) as client:
        response = client.get("/", follow_redirects=True)
        assert response.status_code == 503
        assert "frontend is not built" in response.text.lower()


def test_built_frontend_serves_app_and_refresh_routes(api_dir):
    dist = api_dir / "ui-dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id='root'>Sentinel build</div>", encoding="utf-8")
    (dist / "assets" / "bundle.js").write_text("console.log('built')", encoding="utf-8")
    app = create_app(api_dir / "built.sqlite", frontend_dist=dist)
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/clients/C-001").text == "<!doctype html><div id='root'>Sentinel build</div>"
        assert client.get("/assets/bundle.js").text == "console.log('built')"
        assert client.get("/api/does-not-exist").status_code == 404
