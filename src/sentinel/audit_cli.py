"""PowerShell-friendly audit-chain and independent replay command."""

from __future__ import annotations

import argparse
import hashlib
import json

from sentinel.audit_store import AuditStore
from sentinel.auditor import IndependentAuditor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a Sentinel simulation run audit trail.")
    parser.add_argument("--database", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--tamper-copy", action="store_true")
    args = parser.parse_args(argv)
    store = AuditStore(args.database)
    try:
        info = store.run_info(args.run_id)
        if info is None:
            print(f"Unknown run ID: {args.run_id}")
            return 2
        if args.tamper_copy:
            path, verification = store.tamper_copy(args.run_id)
            print(f"Tamper copy: {path}")
            print(f"Integrity: {'PASS' if verification.valid else 'FAIL'}")
            print(verification.explanation)
            return 0 if not verification.valid else 1
        events = store.events(args.run_id)
        if not events or events[0]["event_type"] != "RUN_INITIALIZED":
            print("Run initialization event is missing.")
            return 1
        seed = events[0]["payload"]["seed"]
        secret = hashlib.sha256(f"sentinel-v2-demo-run:{args.run_id}:{seed}".encode("utf-8")).digest()
        report = IndependentAuditor().audit(store, args.run_id, signing_secret=secret)
        print(json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True))
        return 0 if report.passed else 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
