"""Load the checked-in deterministic synthetic universe and client fixtures."""

from __future__ import annotations

import random
from pathlib import Path

from pydantic import ValidationError

from sentinel.config import DATA_DIR, ConfigurationError, load_yaml
from sentinel.models import Client, Instrument, SyntheticEvent


def load_instruments(path: str | Path | None = None) -> tuple[Instrument, ...]:
    source = Path(path) if path is not None else DATA_DIR / "instruments.yaml"
    try:
        instruments = tuple(Instrument.model_validate(row) for row in load_yaml(source))
    except (ValidationError, TypeError) as exc:
        raise ConfigurationError(f"invalid instrument configuration {source}: {exc}") from exc
    ids = [item.instrument_id for item in instruments]
    if len(instruments) != 25:
        raise ConfigurationError(f"instrument universe must contain exactly 25 rows; found {len(instruments)}")
    if len(ids) != len(set(ids)):
        raise ConfigurationError("instrument IDs must be unique")
    return tuple(sorted(instruments, key=lambda item: item.instrument_id))


def load_clients(path: str | Path | None = None, *, seed: int = 20270104) -> tuple[Client, ...]:
    """Load exactly 50 fixture clients, deterministically varying only tagged fields by seed."""
    source = Path(path) if path is not None else DATA_DIR / "clients.yaml"
    try:
        rows = load_yaml(source)
        rng = random.Random(seed)
        clients = []
        for row in rows:
            values = dict(row)
            if values.pop("seeded_profile", False):
                values["profile"] = rng.choice(("P1", "P2", "P3", "P4", "P5"))
            if values.pop("seeded_cash_range_paise", None) is not None:
                low, high = row["seeded_cash_range_paise"]
                values["portfolio"] = dict(values["portfolio"])
                values["portfolio"]["cash"] = {"amount_paise": rng.randint(low, high)}
            clients.append(Client.model_validate(values))
    except (ValidationError, TypeError, KeyError) as exc:
        raise ConfigurationError(f"invalid client configuration {source}: {exc}") from exc
    ids = [client.client_id for client in clients]
    if len(clients) != 50:
        raise ConfigurationError(f"client fixture must contain exactly 50 rows; found {len(clients)}")
    if len(ids) != len(set(ids)):
        raise ConfigurationError("client IDs must be unique")
    return tuple(sorted(clients, key=lambda client: client.client_id))


def validate_client_holdings(
    clients: tuple[Client, ...], instruments: tuple[Instrument, ...]
) -> None:
    """Check fixture holdings reference known instruments and obey their lot sizes."""
    by_id = {instrument.instrument_id: instrument for instrument in instruments}
    for client in clients:
        for holding in client.portfolio.holdings:
            instrument = by_id.get(holding.instrument_id)
            if instrument is None:
                raise ConfigurationError(
                    f"client {client.client_id} holds unknown instrument {holding.instrument_id}"
                )
            if holding.quantity <= 0 or holding.quantity % instrument.lot_size:
                raise ConfigurationError(
                    f"client {client.client_id} holding {holding.instrument_id} quantity "
                    f"{holding.quantity} is not a positive multiple of lot size {instrument.lot_size}"
                )


def load_synthetic_universe(*, seed: int = 20270104) -> tuple[tuple[Instrument, ...], tuple[Client, ...]]:
    """Load the standard instruments and clients and validate their references."""
    instruments = load_instruments()
    clients = load_clients(seed=seed)
    validate_client_holdings(clients, instruments)
    return instruments, clients


def load_event_configuration(path: str | Path | None = None) -> dict:
    """Return the raw validated-by-schema event schedule document for later milestones."""
    source = Path(path) if path is not None else DATA_DIR / "events.yaml"
    data = load_yaml(source)
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise ConfigurationError(f"event configuration {source} must contain an events list")
    try:
        events = [SyntheticEvent.model_validate(event) for event in data["events"]]
    except ValidationError as exc:
        raise ConfigurationError(f"invalid event configuration {source}: {exc}") from exc
    event_ids = [event.event_id for event in events]
    if len(event_ids) != len(set(event_ids)):
        raise ConfigurationError("event IDs must be unique")
    return data
