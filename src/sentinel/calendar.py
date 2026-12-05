"""Trading-day calendar helpers for the synthetic simulation."""

from datetime import date, timedelta


SIMULATION_START = date(2027, 1, 4)
TRADING_DAYS = 504


def trading_calendar(
    count: int = TRADING_DAYS, *, start: date = SIMULATION_START
) -> tuple[date, ...]:
    """Return `count` consecutive weekdays, with holidays intentionally ignored."""
    if count < 0:
        raise ValueError("trading-day count must be nonnegative")
    days: list[date] = []
    current = start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)
