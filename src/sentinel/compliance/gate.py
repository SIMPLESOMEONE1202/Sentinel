"""Fail-closed Compliance Gate. This module does not sign or execute orders."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any, Mapping

from pydantic import ValidationError
import secrets

from sentinel.compliance.calculations import portfolio_violations, project_portfolio
from sentinel.compliance.rules import RULE_FUNCTIONS
from sentinel.compliance.types import (
    ActiveBreachRef,
    DecisionOutcome,
    DecisionRecord,
    GateContext,
    RuleResult,
    RuleStatus,
    TradeProposal,
    valid_side,
)
from sentinel.signing import AuthorizedOrder, _create_authorized_order


class ComplianceGate:
    """Evaluate every rule and retain each proposal decision, including rejections."""

    def __init__(self, signing_secret: bytes | None = None) -> None:
        self.__signing_secret = signing_secret or secrets.token_bytes(32)
        if len(self.__signing_secret) < 32:
            raise ValueError("per-run signing secret must be at least 32 bytes")
        self._seen_order_ids: set[str] = set()
        self._decisions: list[DecisionRecord] = []
        self._authorized_order_ids: set[str] = set()

    @property
    def decisions(self) -> tuple[DecisionRecord, ...]:
        return tuple(self._decisions)

    @property
    def seen_order_ids(self) -> frozenset[str]:
        return frozenset(self._seen_order_ids)

    def evaluate_many(
        self,
        proposals: tuple[TradeProposal | Mapping[str, Any], ...] | list[TradeProposal | Mapping[str, Any]],
        context: GateContext,
    ) -> tuple[DecisionRecord, ...]:
        ordered = sorted(proposals, key=lambda item: (
            str(item.client_id if isinstance(item, TradeProposal) else item.get("client_id", "")),
            str(item.proposal_id if isinstance(item, TradeProposal) else item.get("proposal_id", "")),
        ))
        return tuple(self.evaluate(proposal, context) for proposal in ordered)

    def evaluate(
        self,
        proposal_input: TradeProposal | Mapping[str, Any],
        context: GateContext,
    ) -> DecisionRecord:
        try:
            proposal = proposal_input if isinstance(proposal_input, TradeProposal) else TradeProposal.model_validate(proposal_input)
        except (ValidationError, TypeError, ValueError) as exc:
            decision = self._invalid_input_decision(proposal_input, context, exc)
            self._decisions.append(decision)
            raw_order = proposal_input.get("order_id") if isinstance(proposal_input, Mapping) else None
            if raw_order:
                self._seen_order_ids.add(str(raw_order))
            return decision

        current_context = replace(context, seen_order_ids=frozenset(self._seen_order_ids))
        results: list[RuleResult] = []
        projection = None
        try:
            projection = project_portfolio(current_context, proposal)
        except Exception:
            # Individual rules below independently catch projection errors and fail closed.
            pass
        for rule_function in RULE_FUNCTIONS:
            try:
                result = rule_function(current_context, proposal)
                results.append(result)
            except Exception as exc:  # Validation/calc errors become explicit hard failures.
                index = len(results) + 1
                rule_id = f"RULE-{index:02d}"
                results.append(RuleResult(
                    rule_id=rule_id,
                    status=RuleStatus.FAIL,
                    observed_value=f"evaluation error: {type(exc).__name__}: {exc}",
                    limit="valid calculation",
                    explanation=f"{rule_id} evaluation failed; proposal rejected closed ({type(exc).__name__}).",
                ))

        results = self._apply_narrow_cure_exemption(current_context, proposal, results)
        failures = [result for result in results if result.status == RuleStatus.FAIL]
        record = DecisionRecord(
            proposal_id=proposal.proposal_id,
            order_id=proposal.order_id,
            client_id=proposal.client_id,
            instrument_id=proposal.instrument_id,
            side=proposal.side,
            quantity=proposal.quantity,
            proposed_price_paise=proposal.proposed_price_paise,
            simulation_day=proposal.simulation_day,
            portfolio_version=proposal.portfolio_version,
            outcome=DecisionOutcome.REJECTED if failures else DecisionOutcome.ACCEPTED,
            rule_results=tuple(results),
            rejection_explanations=tuple(result.explanation for result in failures),
            fee_paise=projection.fee_paise if projection else 0,
            projected_nav_paise=projection.nav_paise if projection else None,
        )
        self._decisions.append(record)
        if proposal.order_id:
            self._seen_order_ids.add(proposal.order_id)
        return record

    def authorize(self, decision: DecisionRecord, proposal: TradeProposal) -> AuthorizedOrder:
        """Sign only an accepted decision issued by this Gate for the exact proposal."""
        if decision.outcome != DecisionOutcome.ACCEPTED or decision not in self._decisions:
            raise ValueError("only a Gate-issued accepted decision can be authorized")
        if decision.proposal_id != proposal.proposal_id or decision.order_id != proposal.order_id:
            raise ValueError("decision does not match proposal")
        fields = (
            ("client_id", proposal.client_id), ("instrument_id", proposal.instrument_id),
            ("side", proposal.side), ("quantity", proposal.quantity),
            ("proposed_price_paise", proposal.proposed_price_paise),
            ("simulation_day", proposal.simulation_day),
            ("portfolio_version", proposal.portfolio_version),
        )
        if any(getattr(decision, key) != value for key, value in fields):
            raise ValueError("proposal fields differ from the Gate-approved decision")
        if proposal.order_id in self._authorized_order_ids:
            raise ValueError("order ID has already been authorized")
        authorization = _create_authorized_order(proposal, self.__signing_secret)
        self._authorized_order_ids.add(proposal.order_id)
        return authorization

    @staticmethod
    def _invalid_input_decision(
        raw: Any, context: GateContext, error: Exception
    ) -> DecisionRecord:
        values = raw if isinstance(raw, Mapping) else {}

        def safe_int(field: str, default: int) -> int:
            try:
                return int(values.get(field, default))
            except (TypeError, ValueError):
                return default

        rule_results = [RuleResult(
            rule_id="RULE-02",
            status=RuleStatus.FAIL,
            observed_value=f"invalid proposal payload: {type(error).__name__}: {error}",
            limit="valid proposal fields",
            explanation="Proposal payload is invalid; the Gate fails closed.",
        )]
        rule_results.extend(RuleResult(
            rule_id=f"RULE-{index:02d}",
            status=RuleStatus.NOT_APPLICABLE,
            observed_value="invalid proposal payload",
            limit="n/a",
            explanation="This check could not be safely evaluated because proposal validation failed.",
        ) for index in range(1, 16) if index != 2)
        return DecisionRecord(
            proposal_id=str(values.get("proposal_id") or f"invalid-{len(rule_results)}-{context.day}"),
            order_id=str(values.get("order_id") or "invalid-order"),
            client_id=str(values.get("client_id") or "unknown-client"),
            instrument_id=str(values.get("instrument_id") or "unknown-instrument"),
            side=str(values.get("side") or "unknown"),
            quantity=safe_int("quantity", 0),
            proposed_price_paise=safe_int("proposed_price_paise", 0),
            simulation_day=safe_int("simulation_day", context.day),
            portfolio_version=safe_int("portfolio_version", -1),
            outcome=DecisionOutcome.REJECTED,
            rule_results=tuple(sorted(rule_results, key=lambda item: item.rule_id)),
            rejection_explanations=("Proposal payload is invalid; the Gate fails closed.",),
        )

    @staticmethod
    def _apply_narrow_cure_exemption(
        context: GateContext,
        proposal: TradeProposal,
        results: list[RuleResult],
    ) -> list[RuleResult]:
        if not proposal.corrective:
            return results
        active = {
            (ref.rule_id, ref.scope_id): ref
            for ref in context.active_breaches
            if ref.client_id == proposal.client_id and ref.rule_id in {f"RULE-{index:02d}" for index in range(7, 12)}
        }
        if not active:
            return results
        try:
            before = project_portfolio(context, client_id=proposal.client_id)
            after = project_portfolio(context, proposal)
            before_violations = portfolio_violations(context, before)
            after_violations = portfolio_violations(context, after)
        except Exception:
            return results

        if not set(after_violations).issubset(before_violations):
            return results
        if any(after_violations[key].severity > before_violations[key].severity for key in after_violations):
            return results
        reduced = {
            key for key in set(before_violations) & set(after_violations)
            if after_violations[key].severity < before_violations[key].severity
        } | {
            key for key in set(before_violations) - set(after_violations)
        }
        active_reduced_rules = {key[0] for key in reduced if key in active}
        if not active_reduced_rules:
            return results
        if valid_side(proposal) is None:
            return results
        # Corrective BUYs cannot use the exemption to cross a BUY headroom ceiling.
        if valid_side(proposal).value == "BUY":
            client = context.client(proposal.client_id)
            if client is None:
                return results
            profile = context.policy.profiles[client.profile]
            for name in ("equity", "debt", "gold"):
                ceiling = profile.__getattribute__(name).upper * (
                    Decimal(1) - context.policy.global_policy.buy_headroom[name]
                )
                if after.allocation_weights[name] > ceiling:
                    return results

        updated: list[RuleResult] = []
        for result in results:
            if result.rule_id in active_reduced_rules and result.status == RuleStatus.FAIL:
                updated.append(result.model_copy(update={
                    "status": RuleStatus.PASS,
                    "observed_value": f"corrective; before={before_violations}; after={after_violations}",
                    "explanation": "Corrective proposal strictly reduces an active RULE-07..RULE-11 breach, worsens no existing breach, and creates no new hard portfolio violation.",
                }))
            else:
                updated.append(result)
        return updated
