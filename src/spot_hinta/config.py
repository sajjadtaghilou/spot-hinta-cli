"""Configuration loading: defaults < config file < env vars < CLI flags."""

from __future__ import annotations

import json
import os
from dataclasses import fields, replace
from pathlib import Path

from .core import PricingConfig

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "spot-hinta" / "config.json"

# Config-file key / env var for each PricingConfig field.
_ENV_VARS = {
    "margin_c": "SPOT_HINTA_MARGIN_C",
    "transfer_day_c": "SPOT_HINTA_TRANSFER_DAY_C",
    "transfer_night_c": "SPOT_HINTA_TRANSFER_NIGHT_C",
    "electricity_tax_c": "SPOT_HINTA_ELECTRICITY_TAX_C",
    "night_start_hour": "SPOT_HINTA_NIGHT_START",
    "night_end_hour": "SPOT_HINTA_NIGHT_END",
}

# Friendlier aliases accepted in the config file.
_FILE_ALIASES = {
    "margin": "margin_c",
    "transfer_day": "transfer_day_c",
    "transfer_night": "transfer_night_c",
    "electricity_tax": "electricity_tax_c",
    "tax": "electricity_tax_c",
    "night_start": "night_start_hour",
    "night_end": "night_end_hour",
}


def parse_night_window(text: str) -> tuple[int, int]:
    """Parse ``22-07`` (also ``22:00-07:00``) into (start_hour, end_hour)."""
    parts = text.replace(":", " ").replace("-", " ").split()
    # Accept "22-07" and "22:00-07:00"; minutes must be zero because
    # transfer windows in Finland switch on the hour.
    try:
        if len(parts) == 2:
            start, end = int(parts[0]), int(parts[1])
        elif len(parts) == 4:
            start, start_min, end, end_min = (int(p) for p in parts)
            if start_min or end_min:
                raise ValueError
        else:
            raise ValueError
    except ValueError:
        raise ValueError(
            f"invalid night window {text!r}: expected e.g. 22-07"
        ) from None
    if not (0 <= start <= 23 and 0 <= end <= 23):
        raise ValueError(f"invalid night window {text!r}: hours must be 0-23")
    return start, end


def _coerce(field_name: str, value: object, source: str) -> float | int:
    try:
        if field_name.endswith("_hour"):
            hour = int(value)  # type: ignore[arg-type]
            if not 0 <= hour <= 23:
                raise ValueError
            return hour
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ValueError(f"invalid value for {field_name} in {source}: {value!r}") from None


def load_config(
    path: Path | None = None,
    *,
    use_file: bool = True,
    env: dict[str, str] | None = None,
    overrides: dict[str, object] | None = None,
) -> PricingConfig:
    """Build a PricingConfig from file, environment and CLI overrides.

    ``path`` defaults to ``~/.config/spot-hinta/config.json``; a missing
    default file is fine, a missing explicitly named file is an error.
    """
    config = PricingConfig()
    known = {f.name for f in fields(PricingConfig)}

    if use_file:
        config_path = path if path is not None else DEFAULT_CONFIG_PATH
        if config_path.exists():
            try:
                data = json.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(f"cannot read config {config_path}: {exc}") from exc
            if not isinstance(data, dict):
                raise ValueError(f"config {config_path} must contain a JSON object")
            updates: dict[str, object] = {}
            for key, value in data.items():
                field_name = _FILE_ALIASES.get(key, key)
                if field_name == "night_window":
                    start, end = parse_night_window(str(value))
                    updates["night_start_hour"] = start
                    updates["night_end_hour"] = end
                elif field_name in known:
                    updates[field_name] = _coerce(field_name, value, str(config_path))
                else:
                    raise ValueError(
                        f"unknown key {key!r} in {config_path} "
                        f"(known keys: {', '.join(sorted(known | set(_FILE_ALIASES)))})"
                    )
            config = replace(config, **updates)  # type: ignore[arg-type]
        elif path is not None:
            raise ValueError(f"config file not found: {config_path}")

    environ = os.environ if env is None else env
    env_updates = {
        field_name: _coerce(field_name, environ[var], f"environment variable {var}")
        for field_name, var in _ENV_VARS.items()
        if var in environ
    }
    if env_updates:
        config = replace(config, **env_updates)  # type: ignore[arg-type]

    if overrides:
        clean = {k: v for k, v in overrides.items() if v is not None}
        if clean:
            config = replace(config, **clean)  # type: ignore[arg-type]

    return config
