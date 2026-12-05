"""Load and validate policy and synthetic fixture YAML."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from sentinel.models import PolicyConfiguration

DATA_DIR = Path(__file__).resolve().parent / "data"


class ConfigurationError(ValueError):
    """Raised when a YAML file cannot be parsed into its required domain model."""


def load_yaml(path: str | Path) -> Any:
    """Read one YAML document and reject empty documents."""
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as stream:
            data = yaml.safe_load(stream)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"could not load configuration {source}: {exc}") from exc
    if data is None:
        raise ConfigurationError(f"configuration {source} is empty")
    return data


def load_policy(path: str | Path | None = None) -> PolicyConfiguration:
    """Load and validate the profile and global policy configuration."""
    source = Path(path) if path is not None else DATA_DIR / "policies.yaml"
    try:
        return PolicyConfiguration.model_validate(load_yaml(source))
    except ValidationError as exc:
        raise ConfigurationError(f"invalid policy configuration {source}: {exc}") from exc
