"""Small Gate-to-ledger HMAC authorization boundary."""

from __future__ import annotations

import hashlib
import hmac
import json

from pydantic import Field

from sentinel.models import DomainModel, Side


class AuthorizedOrder(DomainModel):
    proposal_id: str
    order_id: str
    client_id: str
    instrument_id: str
    side: Side
    quantity: int = Field(gt=0)
    reference_price_paise: int = Field(gt=0)
    simulation_day: int = Field(ge=0)
    portfolio_version: int = Field(ge=0)
    signature: str = Field(min_length=64, max_length=64)


def _canonical_order_fields(order: AuthorizedOrder | dict) -> bytes:
    if isinstance(order, AuthorizedOrder):
        values = order.model_dump(exclude={"signature"}, mode="json")
    else:
        values = {key: order[key] for key in (
            "proposal_id", "order_id", "client_id", "instrument_id", "side",
            "quantity", "reference_price_paise", "simulation_day", "portfolio_version",
        )}
    return json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _create_authorized_order(proposal, secret: bytes) -> AuthorizedOrder:
    """Private signing function; only ComplianceGate exposes authorization."""
    values = {
        "proposal_id": proposal.proposal_id,
        "order_id": proposal.order_id,
        "client_id": proposal.client_id,
        "instrument_id": proposal.instrument_id,
        "side": proposal.side,
        "quantity": proposal.quantity,
        "reference_price_paise": proposal.proposed_price_paise,
        "simulation_day": proposal.simulation_day,
        "portfolio_version": proposal.portfolio_version,
    }
    signature = hmac.new(secret, _canonical_order_fields(values), hashlib.sha256).hexdigest()
    return AuthorizedOrder(**values, signature=signature)


def verify_authorized_order(order: AuthorizedOrder, secret: bytes) -> bool:
    expected = hmac.new(secret, _canonical_order_fields(order), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, order.signature)
