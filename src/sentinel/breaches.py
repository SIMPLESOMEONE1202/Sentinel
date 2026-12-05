"""Independent breach lifecycle tracking for portfolio-state violations."""

from __future__ import annotations

from decimal import Decimal

from pydantic import Field

from sentinel.compliance.calculations import portfolio_violations, project_portfolio
from sentinel.compliance.types import (
    ActiveBreachRef,
    BreachCause,
    BreachOrigin,
    GateContext,
    RuleStatus,
)
from sentinel.models import DomainModel


class BreachRecord(DomainModel):
    breach_id: str
    client_id: str
    rule_id: str
    scope_id: str
    origin: BreachOrigin
    cause: BreachCause
    first_detected_day: int = Field(ge=0)
    deadline_day: int = Field(ge=0)
    last_observed_day: int = Field(ge=0)
    observed_value: str
    limit_value: str
    severity: Decimal = Field(ge=Decimal("0"))
    status: str = "OPEN"
    resolved_day: int | None = None
    time_to_cure_days: int | None = None
    resolution_source: str | None = None
    incident_recorded: bool = False


class BreachIncident(DomainModel):
    incident_id: str
    incident_type: str = "UNCURED_BREACH"
    breach_id: str
    client_id: str
    rule_id: str
    scope_id: str
    day: int = Field(ge=0)
    explanation: str


class BreachTracker:
    """Track each rule/scope independently and preserve its original cure deadline."""

    def __init__(self) -> None:
        self._records: dict[str, BreachRecord] = {}
        self._open_by_key: dict[tuple[str, str, str], str] = {}
        self._incidents: list[BreachIncident] = []

    @property
    def records(self) -> tuple[BreachRecord, ...]:
        return tuple(sorted(self._records.values(), key=lambda item: (item.client_id, item.rule_id, item.scope_id, item.first_detected_day)))

    @property
    def incidents(self) -> tuple[BreachIncident, ...]:
        return tuple(self._incidents)

    @property
    def open_breaches(self) -> tuple[BreachRecord, ...]:
        return tuple(record for record in self.records if record.status == "OPEN")

    def active_refs(self) -> tuple[ActiveBreachRef, ...]:
        return tuple(ActiveBreachRef(
            breach_id=record.breach_id,
            client_id=record.client_id,
            rule_id=record.rule_id,
            scope_id=record.scope_id,
            severity=record.severity,
        ) for record in self.open_breaches)

    def update(
        self,
        context: GateContext,
        *,
        cause_by_client: dict[str, BreachCause] | None = None,
        origin_by_client: dict[str, BreachOrigin] | None = None,
        resolution_source_by_client: dict[str, str] | None = None,
    ) -> tuple[BreachRecord, ...]:
        """Scan the current marked state, resolve cures, and record overdue incidents once."""
        cause_by_client = cause_by_client or {}
        origin_by_client = origin_by_client or {}
        resolution_source_by_client = resolution_source_by_client or {}
        current_keys: set[tuple[str, str, str]] = set()

        for client_id in sorted(context.clients):
            state = project_portfolio(context, client_id=client_id)
            violations = portfolio_violations(context, state)
            for (_, _), violation in sorted(violations.items()):
                key = (client_id, violation.rule_id, violation.scope_id)
                current_keys.add(key)
                existing_id = self._open_by_key.get(key)
                if existing_id:
                    existing = self._records[existing_id]
                    self._records[existing_id] = existing.model_copy(update={
                        "last_observed_day": context.day,
                        "observed_value": str(violation.observed),
                        "limit_value": str(violation.limit),
                        "severity": violation.severity,
                    })
                    continue
                client = context.client(client_id)
                if client is None:
                    raise ValueError(f"breach scan has no client {client_id}")
                cause = cause_by_client.get(client_id)
                if cause is None:
                    cause = BreachCause.ONBOARDING if context.day == client.onboarding_day else BreachCause.MARKET
                origin = origin_by_client.get(client_id, BreachOrigin.PASSIVE)
                breach_id = f"{client_id}:{violation.rule_id}:{violation.scope_id}:{context.day}"
                record = BreachRecord(
                    breach_id=breach_id,
                    client_id=client_id,
                    rule_id=violation.rule_id,
                    scope_id=violation.scope_id,
                    origin=origin,
                    cause=cause,
                    first_detected_day=context.day,
                    deadline_day=context.day + context.policy.global_policy.cure_window_days,
                    last_observed_day=context.day,
                    observed_value=str(violation.observed),
                    limit_value=str(violation.limit),
                    severity=violation.severity,
                )
                self._records[breach_id] = record
                self._open_by_key[key] = breach_id

        for key, breach_id in tuple(self._open_by_key.items()):
            if key in current_keys:
                continue
            record = self._records[breach_id]
            resolved = record.model_copy(update={
                "status": "RESOLVED",
                "resolved_day": context.day,
                "time_to_cure_days": context.day - record.first_detected_day,
                "resolution_source": resolution_source_by_client.get(key[0], "portfolio returned within hard limit"),
            })
            self._records[breach_id] = resolved
            del self._open_by_key[key]

        for key, breach_id in tuple(self._open_by_key.items()):
            record = self._records[breach_id]
            if context.day >= record.deadline_day and not record.incident_recorded:
                incident = BreachIncident(
                    incident_id=f"UNCURED:{breach_id}",
                    breach_id=breach_id,
                    client_id=record.client_id,
                    rule_id=record.rule_id,
                    scope_id=record.scope_id,
                    day=context.day,
                    explanation=f"Breach remained open through cure deadline day {record.deadline_day}.",
                )
                self._incidents.append(incident)
                self._records[breach_id] = record.model_copy(update={"incident_recorded": True})

        return self.records
