"""Uvicorn entry point for the local API."""

from sentinel.api import create_app

app = create_app()
