"""Independent replay Auditor. This module deliberately never imports the Compliance Gate."""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Any

from pydantic import Field

from sentinel.audit_store import AuditStore, ChainVerification
from sentinel.models import DomainModel
from sentinel.signing import AuthorizedOrder, verify_authorized_order


class AuditReport(DomainModel):
    passed: bool
    chain: ChainVerification
    findings: tuple[str, ...]
    client_count: int = Field(ge=0)
    fill_count: int = Field(ge=0)
    fee_total_paise: int = Field(ge=0)
    limitations: tuple[str, ...] = ()


class IndependentAuditor:
    """Rebuild account balances from source events using calculations separate from the Gate."""

    def audit(self, store: AuditStore, run_id: str, *, signing_secret: bytes,
              expected_clients=None) -> AuditReport:
        chain = store.verify_chain(run_id)
        findings: list[str] = []
        if not chain.valid:
            findings.append(f"hash chain failed at sequence {chain.first_invalid_sequence}: {chain.explanation}")
        events = store.events(run_id)
        if not events or events[0]["event_type"] != "RUN_INITIALIZED":
            return AuditReport(passed=False, chain=chain, findings=tuple((*findings, "initial state event is missing")),
                               client_count=0, fill_count=0, fee_total_paise=0)
        initial = events[0]["payload"]
        clients = {item["client_id"]: {
            "cash": item["portfolio"]["cash"]["amount_paise"],
            "holdings": {row["instrument_id"]: row["quantity"] for row in item["portfolio"]["holdings"]},
            "version": item["portfolio"]["version"],
        } for item in initial["clients"]}
        instruments = {item["instrument_id"]: item for item in initial["instruments"]}
        for client_id, state in clients.items():
            if state["cash"] < 0:
                findings.append(f"negative initial cash for {client_id}")
            for iid, quantity in state["holdings"].items():
                instrument = instruments.get(iid)
                if instrument is None or quantity < 0 or quantity % instrument["lot_size"]:
                    findings.append(f"invalid initial holding for {client_id}/{iid}")
        policy = initial["policy"]
        current_market: dict[str, dict] = {}
        capacities_by_day: dict[tuple[int, str], int] = {}
        filled_capacity: dict[tuple[int, str], int] = {}
        latest_breach_close: dict | None = None
        fills = 0
        fees = 0
        executed_ids: set[str] = set()
        final_snapshot: dict | None = None
        verified_rules = {f"RULE-{number:02d}" for number in range(1, 16)}
        for event in events[1:]:
            kind, payload = event["event_type"], event["payload"]
            if kind == "GATE_DECISION":
                results = payload.get("rule_results", [])
                rule_ids = [item.get("rule_id") for item in results]
                if set(rule_ids) != verified_rules or len(rule_ids) != len(verified_rules):
                    findings.append(f"decision {payload.get('proposal_id', '?')} lacks exactly one trace for each RULE-01..RULE-15")
                statuses = {item.get("status") for item in results}
                if statuses - {"PASS", "FAIL", "NOT_APPLICABLE"}:
                    findings.append(f"decision {payload.get('proposal_id', '?')} contains an unknown rule result")
                failed = any(item.get("status") == "FAIL" for item in results)
                if payload.get("outcome") == "ACCEPTED" and failed:
                    findings.append(f"decision {payload.get('proposal_id', '?')} was accepted with a failed rule")
                if payload.get("outcome") == "REJECTED" and not failed:
                    findings.append(f"decision {payload.get('proposal_id', '?')} was rejected without a failed rule")
            elif kind == "MARKET_SNAPSHOT":
                current_market = payload["instruments"]
                for iid, mark in current_market.items():
                    participation = Decimal(policy["global_policy"]["daily_capacity_participation"])
                    capacities_by_day[(event["simulation_day"], iid)] = int(
                        (Decimal(mark["daily_capacity_paise"]) * participation).to_integral_value(rounding=ROUND_FLOOR)
                    )
            elif kind == "CASH_FLOW":
                client = clients.get(payload["client_id"])
                if client is None:
                    findings.append(f"cash flow references unknown client {payload['client_id']}")
                    continue
                applied = payload["applied_paise"]
                if payload["direction"] == "deposit":
                    client["cash"] += applied
                else:
                    if client["cash"] < applied:
                        findings.append(f"cash flow overdraws {payload['client_id']}")
                    client["cash"] -= applied
                if applied:
                    client["version"] += 1
            elif kind == "FILL":
                try:
                    self._replay_fill(payload, clients, instruments, current_market,
                                      capacities_by_day, filled_capacity, executed_ids, signing_secret)
                    fills += 1
                    fees += payload["fee_paise"]
                except Exception as exc:
                    findings.append(f"fill {payload.get('order_id', '?')} failed independent replay: {exc}")
            elif kind == "DAILY_CLOSE":
                final_snapshot = payload
                try:
                    findings.extend(self._verify_final_state(payload, clients, instruments, policy, current_market))
                except Exception as exc:
                    findings.append(
                        f"independent state verification failed on day {payload.get('day', '?')}: "
                        f"{type(exc).__name__}: {exc}"
                    )
            elif kind == "BREACH_CLOSE":
                latest_breach_close = payload

        if expected_clients is not None:
            expected_by_id = {item.client_id: item for item in expected_clients}
            for client_id, replayed in clients.items():
                actual = expected_by_id.get(client_id)
                if actual is None:
                    findings.append(f"final client {client_id} is absent from in-memory portfolio state")
                    continue
                if actual.portfolio.cash.amount_paise != replayed["cash"]:
                    findings.append(f"cash mismatch for {client_id}: replay={replayed['cash']} actual={actual.portfolio.cash.amount_paise}")
                actual_holdings = {row.instrument_id: row.quantity for row in actual.portfolio.holdings}
                if actual_holdings != replayed["holdings"]:
                    findings.append(f"holding mismatch for {client_id}")
                if actual.portfolio.version != replayed["version"]:
                    findings.append(f"portfolio version mismatch for {client_id}")

        if final_snapshot is None:
            findings.append("final daily portfolio snapshot is missing")
        else:
            if final_snapshot.get("cumulative_fees_paise") != fees:
                findings.append("cumulative transaction fee total does not match replayed fills")
            if latest_breach_close is None:
                findings.append("final breach lifecycle event is missing")
            else:
                findings.extend(self._verify_breach_lifecycle(
                    latest_breach_close, final_snapshot, policy,
                    final_snapshot.get("day", events[-1]["simulation_day"]),
                ))
        return AuditReport(
            passed=chain.valid and not findings,
            chain=chain,
            findings=tuple(findings),
            client_count=len(clients),
            fill_count=fills,
            fee_total_paise=fees,
            limitations=(
                "Historical proposal inputs are not all persisted as a canonical decision context, so the Auditor verifies complete rule traces and accepted/rejected consistency rather than rerunning each historical Gate calculation.",
                "Final independent compliance-state reconstruction covers hard portfolio limits RULE-07 through RULE-12; non-portfolio rules are checked through their persisted decision traces and signed-fill replay.",
            ),
        )

    @staticmethod
    def _replay_fill(payload: dict, clients: dict, instruments: dict, current_market: dict,
                     capacities_by_day: dict, filled_capacity: dict, executed_ids: set[str], signing_secret: bytes) -> None:
        authorization = AuthorizedOrder.model_validate(payload["authorization"])
        if not verify_authorized_order(authorization, signing_secret):
            raise ValueError("signed-order verification failed")
        if authorization.order_id in executed_ids:
            raise ValueError("duplicate order execution")
        if authorization.order_id != payload["order_id"]:
            raise ValueError("fill/order authorization IDs disagree")
        authorized_fields = (
            authorization.proposal_id == payload["proposal_id"]
            and authorization.client_id == payload["client_id"]
            and authorization.instrument_id == payload["instrument_id"]
            and authorization.side.value == payload["side"]
            and authorization.quantity == payload["quantity"]
            and authorization.portfolio_version == payload["portfolio_version_before"]
            and authorization.simulation_day == payload["simulation_day"]
        )
        if not authorized_fields:
            raise ValueError("signed authorization fields do not match the recorded fill")
        client = clients.get(payload["client_id"])
        instrument = instruments.get(payload["instrument_id"])
        mark = current_market.get(payload["instrument_id"])
        if client is None or instrument is None or mark is None:
            raise ValueError("fill is missing source client/instrument/market data")
        if authorization.portfolio_version != client["version"] or authorization.simulation_day != payload["simulation_day"]:
            raise ValueError("fill authorization is stale")
        quantity = payload["quantity"]
        if quantity <= 0 or quantity % instrument["lot_size"]:
            raise ValueError("fill quantity violates instrument lot size")
        if payload["reference_price_paise"] != mark["price_paise"]:
            raise ValueError("fill reference price differs from recorded market mark")
        remaining = capacities_by_day[(payload["simulation_day"], payload["instrument_id"])]
        capacity_key = (payload["simulation_day"], payload["instrument_id"])
        notional_at_reference = quantity * payload["reference_price_paise"]
        if filled_capacity.get(capacity_key, 0) + notional_at_reference > remaining:
            raise ValueError("fill exceeds recorded daily instrument capacity")
        impact = min(Decimal("0.01"), Decimal(notional_at_reference) / Decimal(max(1, mark["daily_capacity_paise"])) * Decimal("0.01"))
        spread = Decimal(instrument["spread_rate"])
        rate = spread + impact
        if authorization.side == "BUY":
            expected_price = int((Decimal(mark["price_paise"]) * (1 + rate)).to_integral_value(rounding=ROUND_CEILING))
            expected_qty = client["holdings"].get(payload["instrument_id"], 0) + quantity
            expected_cash_delta = -(quantity * expected_price + int((Decimal(quantity * expected_price) * Decimal(instrument["fee_rate"])).to_integral_value(rounding=ROUND_CEILING)))
        else:
            held = client["holdings"].get(payload["instrument_id"], 0)
            if quantity > held:
                raise ValueError("short position would result")
            expected_price = int((Decimal(mark["price_paise"]) * (1 - rate)).to_integral_value(rounding=ROUND_FLOOR))
            expected_qty = held - quantity
            gross = quantity * expected_price
            expected_cash_delta = gross - int((Decimal(gross) * Decimal(instrument["fee_rate"])).to_integral_value(rounding=ROUND_CEILING))
        gross = quantity * expected_price
        expected_fee = int((Decimal(gross) * Decimal(instrument["fee_rate"])).to_integral_value(rounding=ROUND_CEILING))
        if payload["execution_price_paise"] != expected_price or payload["gross_notional_paise"] != gross:
            raise ValueError("execution price or gross notional mismatch")
        if payload["fee_paise"] != expected_fee or payload["cash_delta_paise"] != expected_cash_delta:
            raise ValueError("fee or cash movement mismatch")
        if client["cash"] + expected_cash_delta < 0:
            raise ValueError("cash would become negative")
        client["cash"] += expected_cash_delta
        if expected_qty:
            client["holdings"][payload["instrument_id"]] = expected_qty
        else:
            client["holdings"].pop(payload["instrument_id"], None)
        client["version"] += 1
        executed_ids.add(authorization.order_id)
        filled_capacity[capacity_key] = filled_capacity.get(capacity_key, 0) + notional_at_reference

    def _verify_final_state(self, snapshot: dict, replayed: dict, instruments: dict,
                            policy: dict, market: dict) -> list[str]:
        findings: list[str] = []
        if snapshot["portfolios"] != {
            client_id: {"cash": state["cash"], "holdings": state["holdings"], "version": state["version"]}
            for client_id, state in replayed.items()
        }:
            findings.append("daily close snapshot differs from independently replayed cash, holdings, or versions")
        profiles = policy["profiles"]
        for client_id, state in replayed.items():
            client_meta = snapshot["clients"].get(client_id)
            if not client_meta:
                findings.append(f"daily close client metadata missing for {client_id}")
                continue
            profile = profiles[client_meta["profile"]]
            values: dict[str, int] = {}
            nav = state["cash"]
            for iid, quantity in state["holdings"].items():
                inst, mark = instruments[iid], market[iid]
                value = quantity * mark["price_paise"]
                values[iid] = value
                nav += value
                if quantity < 0 or quantity % inst["lot_size"]:
                    findings.append(f"lot/short invariant failed for {client_id}/{iid}")
            if state["cash"] < 0 or nav < 0:
                findings.append(f"cash or NAV invariant failed for {client_id}")
                continue
            recorded_nav = snapshot.get("nav_paise", {}).get(client_id)
            if recorded_nav != nav:
                findings.append(f"NAV mismatch for {client_id}: replay={nav} recorded={recorded_nav}")
            allocation = {"equity": 0, "debt": 0, "gold": 0, "cash_liquid": state["cash"]}
            issuer: dict[str, int] = {}
            sectors: dict[str, int] = {}
            debt_value = 0
            duration_value = Decimal(0)
            for iid, value in values.items():
                inst = instruments[iid]
                cls = inst["asset_class"]
                key = "debt" if cls in ("debt", "diversified_debt") else cls if cls in ("equity", "gold") else "cash_liquid"
                allocation[key] += value
                if mark_rating := (market.get(iid) or {}).get("rating"):
                    rating = mark_rating
                else:
                    rating = inst["rating"]
                if rating != "sovereign" and not inst["diversified"]:
                    issuer[inst["issuer"]] = issuer.get(inst["issuer"], 0) + value
                if cls == "equity" and not inst["diversified"] and inst.get("sector"):
                    sectors[inst["sector"]] = sectors.get(inst["sector"], 0) + value
                if cls in ("debt", "diversified_debt"):
                    debt_value += value
                    duration_value += Decimal(value) * Decimal(inst.get("duration_years") or 0)
            violation_keys: set[tuple[str, str]] = set()
            for key in ("equity", "debt", "gold", "cash_liquid"):
                weight = self._ratio(allocation[key], nav)
                band = profile[key]
                if weight < Decimal(band["lower"]) or weight > Decimal(band["upper"]):
                    violation_keys.add(("RULE-07", key))
            for issuer_id, value in issuer.items():
                if self._ratio(value, nav) > Decimal(profile["issuer_cap"]):
                    violation_keys.add(("RULE-08", issuer_id))
            for iid, value in values.items():
                inst = instruments[iid]
                if market[iid].get("rating", inst["rating"]) != "sovereign" and not inst["diversified"]:
                    if self._ratio(value, nav) > Decimal(profile["instrument_cap"]):
                        violation_keys.add(("RULE-09", iid))
            for sector, value in sectors.items():
                if self._ratio(value, nav) > Decimal(profile["sector_cap"]):
                    violation_keys.add(("RULE-10", sector))
            if debt_value and duration_value / Decimal(debt_value) > Decimal(profile["maximum_modified_duration_years"]):
                violation_keys.add(("RULE-11", "portfolio"))
            current_violations = {
                (item["rule_id"], item["scope_id"])
                for item in snapshot.get("open_breaches", []) if item["client_id"] == client_id
            }
            available_cash = max(
                state["cash"] - policy["global_policy"]["liquidity_reserve_paise"]
                - snapshot.get("withdrawals_due_paise", {}).get(client_id, 0), 0,
            )
            liquidatable_holdings = 0
            participation = Decimal(policy["global_policy"]["daily_capacity_participation"])
            liquidity_multiplier = Decimal(snapshot.get("liquidity_multiplier", "1"))
            for iid, quantity in state["holdings"].items():
                inst, mark = instruments[iid], market[iid]
                five_day = Decimal(5) * Decimal(inst["daily_capacity_paise"]) * liquidity_multiplier * participation
                lots = int((five_day / Decimal(mark["price_paise"] * inst["lot_size"])).to_integral_value(rounding=ROUND_FLOOR))
                units = min(quantity, lots * inst["lot_size"])
                liquidatable_holdings += int((Decimal(units * mark["price_paise"]) *
                    (Decimal(1) - Decimal(inst.get("liquidity_haircut_pct", "0")))).to_integral_value(rounding=ROUND_FLOOR))
            liquidity_ratio = self._ratio(min(nav, available_cash + liquidatable_holdings), nav)
            if liquidity_ratio < Decimal(profile["minimum_five_day_liquidatable"]):
                violation_keys.add(("RULE-12", "portfolio"))
            if current_violations != violation_keys:
                findings.append(f"recorded compliance state disagrees with independent hard-limit checks for {client_id}")
        return findings

    @staticmethod
    def _ratio(value_paise: int, nav_paise: int) -> Decimal:
        """Independently treat an empty zero-NAV account's exposures as zero."""
        if nav_paise < 0:
            raise ValueError("replayed NAV cannot be negative")
        if nav_paise == 0:
            if value_paise == 0:
                return Decimal(0)
            raise ValueError("nonzero exposure cannot have zero NAV")
        return Decimal(value_paise) / Decimal(nav_paise)

    @staticmethod
    def _verify_breach_lifecycle(breach_close: dict, snapshot: dict, policy: dict, close_day: int) -> list[str]:
        findings: list[str] = []
        incident_counts: dict[str, int] = {}
        for incident in breach_close.get("incidents", []):
            incident_counts[incident["breach_id"]] = incident_counts.get(incident["breach_id"], 0) + 1
        open_ids: set[str] = set()
        for record in breach_close.get("records", []):
            breach_id = record["breach_id"]
            deadline = record["first_detected_day"] + policy["global_policy"]["cure_window_days"]
            if record["deadline_day"] != deadline:
                findings.append(f"breach {breach_id} has an inconsistent cure deadline")
            if record["status"] == "OPEN":
                open_ids.add(breach_id)
                if close_day >= deadline and not record["incident_recorded"]:
                    findings.append(f"overdue breach {breach_id} has no uncured incident")
                if record["incident_recorded"] and incident_counts.get(breach_id) != 1:
                    findings.append(f"breach {breach_id} must have exactly one uncured incident")
            elif record["status"] == "RESOLVED":
                resolved_day = record.get("resolved_day")
                if resolved_day is None or resolved_day > close_day:
                    findings.append(f"resolved breach {breach_id} has an invalid resolution day")
                elif record.get("time_to_cure_days") != resolved_day - record["first_detected_day"]:
                    findings.append(f"breach {breach_id} has inconsistent time-to-cure")
                if incident_counts.get(breach_id, 0) > 1:
                    findings.append(f"breach {breach_id} has duplicate uncured incidents")
            else:
                findings.append(f"breach {breach_id} has unknown lifecycle status")
        snapshot_open = {item["breach_id"] for item in snapshot.get("open_breaches", [])}
        if open_ids != snapshot_open:
            findings.append("daily close open-breach list disagrees with lifecycle records")
        return findings
