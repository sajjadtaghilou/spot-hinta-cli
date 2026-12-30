"""Fetching prices from the public api.spot-hinta.fi API (no key needed).

Endpoint used: ``GET https://api.spot-hinta.fi/TodayAndDayForward``

It returns today's slots and, once Nord Pool day-ahead prices are
published (usually in the early afternoon, Finnish time), tomorrow's
too.  Entries are 15-minute slots; older hourly data has the same
shape.  See ``core.parse_slots`` for the JSON format.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .core import Slot, parse_slots

API_URL = "https://api.spot-hinta.fi/TodayAndDayForward"
USER_AGENT = f"spot-hinta-cli/{__version__} (+https://sajjadtaghilou.com)"


class FetchError(RuntimeError):
    """Raised when prices cannot be fetched or read."""


def fetch_slots(url: str = API_URL, timeout: float = 10.0) -> list[Slot]:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise FetchError(f"api.spot-hinta.fi returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise FetchError(f"could not reach api.spot-hinta.fi: {exc}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FetchError(f"api.spot-hinta.fi returned invalid JSON: {exc}") from exc
    try:
        return parse_slots(payload)
    except ValueError as exc:
        raise FetchError(str(exc)) from exc


def load_slots_from_file(path: Path) -> list[Slot]:
    """Read a saved API response from disk (offline use, demos, tests)."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FetchError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise FetchError(f"{path} is not valid JSON: {exc}") from exc
    try:
        return parse_slots(payload)
    except ValueError as exc:
        raise FetchError(str(exc)) from exc
