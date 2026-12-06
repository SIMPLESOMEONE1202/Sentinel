"""Uvicorn entry point for the local API."""

import os

from sentinel.calendar import TRADING_DAYS
from sentinel.api import create_app

app = create_app(
    auto_start_baseline=os.environ.get("SENTINEL_AUTOSTART_BASELINE") == "1",
    auto_start_days=int(os.environ.get("SENTINEL_AUTOSTART_DAYS", str(TRADING_DAYS))),
)
