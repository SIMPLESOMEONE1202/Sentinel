from __future__ import annotations

import time
import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sentinel.api import create_app


@pytest.fixture
def e2e_dir():
    root = Path.cwd() / ".test-tmp"
    root.mkdir(exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="e2e-", dir=root))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_small_api_run_reaches_portfolio_decisions_and_audit(e2e_dir: Path):
    app = create_app(e2e_dir / "e2e.sqlite")
    with TestClient(app) as client:
        created = client.post(
            "/api/runs",
            json={"scenario": "baseline", "seed": 7123, "total_days": 2},
        )
        assert created.status_code == 202
        run_id = created.json()["run_id"]

        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            progress_response = client.get(f"/api/runs/{run_id}/progress")
            assert progress_response.status_code == 200
            progress = progress_response.json()
            if progress["status"] in {"completed", "failed"}:
                break
            time.sleep(0.02)
        else:
            raise AssertionError("two-day API simulation did not finish within 30 seconds")

        assert progress["status"] == "completed", progress
        assert progress["completed_days"] == progress["total_days"] == 2

        summary = client.get(f"/api/runs/{run_id}/summary").json()
        assert summary["client_count"] == 50
        assert summary["final_nav"]["paise"] > 0

        clients = client.get(f"/api/runs/{run_id}/clients?limit=1").json()["items"]
        assert len(clients) == 1
        client_id = clients[0]["client_id"]
        details = client.get(f"/api/runs/{run_id}/clients/{client_id}").json()
        assert details["nav"]["paise"] > 0
        assert client.get(f"/api/runs/{run_id}/clients/{client_id}/allocation").status_code == 200
        assert client.get(f"/api/runs/{run_id}/clients/{client_id}/trades").status_code == 200

        decisions = client.get(f"/api/runs/{run_id}/decisions?limit=1").json()["items"]
        assert decisions
        assert len(decisions[0]["rule_results"]) == 15

        audit = client.post(f"/api/runs/{run_id}/audit/verify").json()
        assert audit["integrity"]["valid"] is True
        assert audit["independent_audit"]["passed"] is True
