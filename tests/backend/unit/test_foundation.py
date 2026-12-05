from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from pydantic import ValidationError

from sentinel.config import ConfigurationError, load_policy
from sentinel.models import CashBalance, Instrument
from sentinel.synthetic import (
    load_clients,
    load_event_configuration,
    load_instruments,
    load_synthetic_universe,
)


def test_instrument_count_uniqueness_and_complete_reference_data():
    instruments = load_instruments()
    assert len(instruments) == 25
    assert len({instrument.instrument_id for instrument in instruments}) == 25
    assert all(instrument.name and instrument.issuer for instrument in instruments)
    assert all(instrument.lot_size > 0 for instrument in instruments)
    assert all(instrument.daily_capacity_paise > 0 for instrument in instruments)
    assert all(instrument.minimum_ticket_paise > 0 for instrument in instruments)
    assert all(instrument.price_collar == Decimal("0.02") for instrument in instruments)
    assert {instrument.rating.value for instrument in instruments} >= {"sovereign", "AAA", "AA+", "AA", "A", "BBB"}


def test_instrument_model_rejects_invalid_lot_and_negative_money():
    values = load_instruments()[0].model_dump()
    values["lot_size"] = 0
    with pytest.raises(ValidationError):
        Instrument.model_validate(values)
    values = load_instruments()[0].model_dump()
    values["minimum_ticket_paise"] = -1
    with pytest.raises(ValidationError):
        Instrument.model_validate(values)


def test_client_count_profiles_and_representative_fixtures():
    clients = load_clients()
    assert len(clients) == 50
    assert {client.profile.value for client in clients} == {"P1", "P2", "P3", "P4", "P5"}
    assert all(client.portfolio.client_id == client.client_id for client in clients)
    by_id = {client.client_id: client for client in clients}
    assert by_id["C-041"].portfolio.cash.amount_paise == 6_000_000
    assert "Energy" in by_id["C-042"].excluded_sectors
    assert by_id["C-043"].portfolio.holdings
    assert by_id["C-044"].profile.value == "P4"
    assert by_id["C-049"].profile_review_due_day == 251
    assert by_id["C-050"].portfolio.cash.amount_paise == 5_000_000_000


def test_client_data_is_deterministic_for_same_seed_and_stable():
    first = load_clients(seed=17)
    second = load_clients(seed=17)
    assert [client.model_dump() for client in first] == [client.model_dump() for client in second]
    assert [client.client_id for client in first] == sorted(client.client_id for client in first)
    inst_a, clients_a = load_synthetic_universe(seed=17)
    inst_b, clients_b = load_synthetic_universe(seed=17)
    assert [item.model_dump() for item in inst_a] == [item.model_dump() for item in inst_b]
    assert [item.model_dump() for item in clients_a] == [item.model_dump() for item in clients_b]


def test_policy_loads_all_profiles_and_configurable_limits():
    policy = load_policy()
    assert set(profile.value for profile in policy.profiles) == {"P1", "P2", "P3", "P4", "P5"}
    assert policy.global_policy.daily_capacity_participation == Decimal("0.20")
    assert policy.global_policy.buy_headroom["equity"] == Decimal("0.06")
    assert policy.profiles[next(profile for profile in policy.profiles if profile.value == "P3")].equity.upper == Decimal("0.52")


def test_money_is_integer_paise_and_invalid_fraction_is_rejected():
    assert CashBalance(amount_paise=12345).amount_paise == 12345
    with pytest.raises(ValidationError):
        CashBalance(amount_paise=Decimal("12.5"))
    with pytest.raises(ValidationError):
        CashBalance(amount_paise=-1)


def test_invalid_policy_configuration_is_rejected():
    with TemporaryDirectory(dir=Path.cwd()) as directory:
        invalid = Path(directory) / "bad-policy.yaml"
        invalid.write_text("global_policy: {}\nprofiles: {}\n", encoding="utf-8")
        with pytest.raises(ConfigurationError, match="invalid policy"):
            load_policy(invalid)


def test_event_fixture_contains_configured_schedule_and_status_events():
    data = load_event_configuration()
    events = {event["event_id"]: event for event in data["events"]}
    assert len([event for event in events.values() if event["event_type"] == "deposit_schedule"]) == 20
    assert events["PROFILE-C044-200"]["day"] == 200
    assert events["KYC-C045-300"]["valid"] is False
    assert events["KYC-C045-331"]["valid"] is True
    assert events["RESTRICT-C043-180"]["issuer"] == "Aster Holdings"


def test_invalid_instrument_file_is_rejected():
    with TemporaryDirectory(dir=Path.cwd()) as directory:
        invalid = Path(directory) / "bad-instruments.yaml"
        invalid.write_text("- instrument_id: dup\n  name: bad\n", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            load_instruments(invalid)


def test_invalid_event_schedule_is_rejected():
    with TemporaryDirectory(dir=Path.cwd()) as directory:
        invalid = Path(directory) / "bad-events.yaml"
        invalid.write_text(
            "events:\n  - event_id: bad\n    event_type: deposit_schedule\n    client_id: C-001\n",
            encoding="utf-8",
        )
        from sentinel.synthetic import load_event_configuration

        with pytest.raises(ConfigurationError, match="invalid event"):
            load_event_configuration(invalid)
