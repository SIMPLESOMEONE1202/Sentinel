"""Small SQLite event store with an append-only SHA-256 hash chain."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any


GENESIS_HASH = "0" * 64


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _plain(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "value") and isinstance(value.value, str):
        return value.value
    return value


def canonical_json(value: Any) -> str:
    return json.dumps(_plain(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _event_hash(run_id: str, sequence: int, event_type: str, day: int | None,
                payload_json: str, previous_hash: str) -> str:
    content = canonical_json({
        "run_id": run_id, "sequence": sequence, "event_type": event_type,
        "day": day, "payload_json": payload_json, "previous_hash": previous_hash,
    })
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ChainVerification:
    valid: bool
    first_invalid_sequence: int | None
    first_invalid_event_id: str | None
    event_count: int
    explanation: str


class AuditStore:
    """One local SQLite file or in-memory database, with deterministic event order."""

    def __init__(self, path: str | Path = ":memory:"):
        self.path = str(path)
        self._lock = threading.RLock()
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                event_count INTEGER NOT NULL DEFAULT 0,
                last_hash TEXT NOT NULL,
                scenario TEXT NOT NULL,
                seed INTEGER NOT NULL,
                status TEXT NOT NULL,
                completed_days INTEGER NOT NULL DEFAULT 0,
                total_days INTEGER NOT NULL DEFAULT 504,
                error TEXT,
                created_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT NOT NULL,
                run_id TEXT NOT NULL REFERENCES runs(run_id),
                sequence INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                simulation_day INTEGER,
                payload_json TEXT NOT NULL,
                previous_hash TEXT NOT NULL,
                event_hash TEXT NOT NULL,
                PRIMARY KEY (run_id, sequence),
                UNIQUE (run_id, event_id)
            );
        """)
        columns = {row[1] for row in self._connection.execute("PRAGMA table_info(runs)")}
        if "error" not in columns:
            self._connection.execute("ALTER TABLE runs ADD COLUMN error TEXT")
        if "created_at" not in columns:
            self._connection.execute("ALTER TABLE runs ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")
        self._connection.commit()

    def create_run(self, run_id: str, *, initial_clients, instruments, policy, scenario: str, seed: int,
                   synthetic_events=()) -> None:
        created_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._connection.execute(
                "INSERT INTO runs(run_id, event_count, last_hash, scenario, seed, status, completed_days, total_days, created_at) "
                "VALUES (?, 0, ?, ?, ?, 'running', 0, 504, ?)", (run_id, GENESIS_HASH, scenario, seed, created_at)
            )
            self._connection.commit()
        self.append_event(run_id, "RUN_INITIALIZED", None, {
            "clients": initial_clients, "instruments": instruments,
            "policy": policy, "scenario": scenario, "seed": seed,
            "synthetic_events": synthetic_events,
        })

    def append_event(self, run_id: str, event_type: str, day: int | None, payload: Any) -> int:
        payload_json = canonical_json(payload)
        connection = self._connection
        with self._lock:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute("SELECT event_count, last_hash FROM runs WHERE run_id=?", (run_id,)).fetchone()
                if row is None:
                    raise ValueError(f"unknown audit run {run_id}")
                sequence = row["event_count"] + 1
                previous_hash = row["last_hash"]
                event_id = f"{run_id}-EV-{sequence:08d}"
                event_hash = _event_hash(run_id, sequence, event_type, day, payload_json, previous_hash)
                connection.execute(
                    "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (event_id, run_id, sequence, event_type, day, payload_json, previous_hash, event_hash),
                )
                connection.execute("UPDATE runs SET event_count=?, last_hash=? WHERE run_id=?",
                                   (sequence, event_hash, run_id))
                if event_type == "DAILY_CLOSE" and day is not None:
                    connection.execute(
                        "UPDATE runs SET completed_days=?, status=CASE WHEN ? >= total_days THEN 'completed' ELSE status END WHERE run_id=?",
                        (day + 1, day + 1, run_id),
                    )
                connection.commit()
                return sequence
            except Exception:
                connection.rollback()
                raise

    def events(self, run_id: str) -> tuple[dict[str, Any], ...]:
        with self._lock:
            rows = self._connection.execute("SELECT * FROM events WHERE run_id=? ORDER BY sequence", (run_id,)).fetchall()
            return tuple({**dict(row), "payload": json.loads(row["payload_json"])} for row in rows)

    def run_info(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
            return dict(row) if row is not None else None

    def list_runs(self, *, limit: int = 100, offset: int = 0) -> tuple[dict[str, Any], ...]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT * FROM runs ORDER BY rowid DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
            return tuple(dict(row) for row in rows)

    def set_status(self, run_id: str, status: str, error: str | None = None) -> None:
        if status not in {"queued", "running", "completed", "failed"}:
            raise ValueError(f"unsupported run status {status}")
        with self._lock:
            self._connection.execute("UPDATE runs SET status=?, error=? WHERE run_id=?", (status, error, run_id))
            self._connection.commit()

    def mark_unfinished_interrupted(self) -> int:
        with self._lock:
            cursor = self._connection.execute(
                "UPDATE runs SET status='failed', error='interrupted by application restart' "
                "WHERE status IN ('queued', 'running')"
            )
            self._connection.commit()
            return cursor.rowcount

    def query_events(self, run_id: str, *, event_type: str | None = None,
                     limit: int = 100, offset: int = 0, descending: bool = False) -> tuple[dict[str, Any], ...]:
        order = "DESC" if descending else "ASC"
        with self._lock:
            if event_type is None:
                rows = self._connection.execute(
                    f"SELECT * FROM events WHERE run_id=? ORDER BY sequence {order} LIMIT ? OFFSET ?",
                    (run_id, limit, offset),
                ).fetchall()
            else:
                rows = self._connection.execute(
                    f"SELECT * FROM events WHERE run_id=? AND event_type=? ORDER BY sequence {order} LIMIT ? OFFSET ?",
                    (run_id, event_type, limit, offset),
                ).fetchall()
            return tuple({**dict(row), "payload": json.loads(row["payload_json"])} for row in rows)

    def latest_event(self, run_id: str, event_type: str) -> dict[str, Any] | None:
        rows = self.query_events(run_id, event_type=event_type, limit=1, descending=True)
        return rows[0] if rows else None

    def set_total_days(self, run_id: str, total_days: int) -> None:
        if total_days < 1:
            raise ValueError("total_days must be positive")
        with self._lock:
            self._connection.execute("UPDATE runs SET total_days=? WHERE run_id=?", (total_days, run_id))
            self._connection.commit()
        info = self.run_info(run_id)
        if info and info["completed_days"] >= total_days:
            with self._lock:
                self._connection.execute("UPDATE runs SET status='completed' WHERE run_id=?", (run_id,))
                self._connection.commit()

    def verify_chain(self, run_id: str) -> ChainVerification:
        with self._lock:
            run = self._connection.execute("SELECT event_count, last_hash FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                return ChainVerification(False, 1, None, 0, "run record is missing")
            rows = self._connection.execute("SELECT * FROM events WHERE run_id=? ORDER BY sequence", (run_id,)).fetchall()
            previous = GENESIS_HASH
            expected_sequence = 1
            for row in rows:
                if row["sequence"] != expected_sequence:
                    return ChainVerification(False, expected_sequence, row["event_id"], len(rows), "event sequence is missing or reordered")
                if row["previous_hash"] != previous:
                    return ChainVerification(False, expected_sequence, row["event_id"], len(rows), "previous event hash does not match")
                expected = _event_hash(run_id, row["sequence"], row["event_type"], row["simulation_day"],
                                       row["payload_json"], row["previous_hash"])
                if expected != row["event_hash"]:
                    return ChainVerification(False, expected_sequence, row["event_id"], len(rows), "event hash does not match canonical event data")
                previous = row["event_hash"]
                expected_sequence += 1
            if len(rows) != run["event_count"] or previous != run["last_hash"]:
                return ChainVerification(False, expected_sequence, None, len(rows), "run event count or final hash does not match")
            return ChainVerification(True, None, None, len(rows), "event chain is intact and sequential")

    def tamper_copy(self, run_id: str, *, event_sequence: int = 1) -> tuple[Path, ChainVerification]:
        if self.path == ":memory:":
            raise ValueError("tamper demonstration requires a file-backed audit database")
        temp_dir = Path(tempfile.mkdtemp(prefix="sentinel-audit-tamper-", dir=Path(self.path).resolve().parent))
        copy_path = temp_dir / "tampered.sqlite"
        self._connection.commit()
        shutil.copy2(self.path, copy_path)
        connection = sqlite3.connect(copy_path)
        row = connection.execute(
            "SELECT payload_json FROM events WHERE run_id=? AND sequence=?", (run_id, event_sequence)
        ).fetchone()
        if row is None:
            connection.close()
            raise ValueError("event selected for tampering was not found")
        changed = row[0] + " "
        connection.execute("UPDATE events SET payload_json=? WHERE run_id=? AND sequence=?",
                           (changed, run_id, event_sequence))
        connection.commit()
        connection.close()
        verifier = AuditStore(copy_path)
        result = verifier.verify_chain(run_id)
        verifier.close()
        return copy_path, result

    def close(self) -> None:
        with self._lock:
            self._connection.close()
