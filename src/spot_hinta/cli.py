"""Command-line interface for spot-hinta."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Sequence

try:  # zoneinfo is stdlib; tzdata may be missing on some systems
    from zoneinfo import ZoneInfo

    HELSINKI = ZoneInfo("Europe/Helsinki")
except Exception:  # pragma: no cover - exercised only without tzdata
    HELSINKI = None  # type: ignore[assignment]

from . import __version__
from .api import FetchError, fetch_slots, load_slots_from_file
from .config import load_config, parse_night_window
from .core import (
    PricingConfig,
    Slot,
    aggregate_hourly,
    cheapest_block,
    cheapest_slots,
)
from .render import cheapest_to_json, days_to_json, render_cheapest, render_days

EPILOG = """\
examples:
  spot-hinta                        today's (and tomorrow's) prices
  spot-hinta --hourly               average 15-min slots into hours
  spot-hinta --tomorrow             only tomorrow (after ~14:00 EET)
  spot-hinta --cheapest 6           cheapest 6 upcoming hours, slot by slot
  spot-hinta --cheapest 3 --block   cheapest contiguous 3 h block (EV, boiler)
  spot-hinta --json | jq .          machine-readable output
  spot-hinta --margin 0.49 --transfer-day 3.90 --transfer-night 1.90

all-in price:
  all-in = spot incl. VAT + retailer margin + grid transfer (day/night)
           + electricity tax.  All adders are c/kWh incl. VAT, as printed
           on your bill.  Built-in defaults are round-number examples --
           set your own contract values in
           ~/.config/spot-hinta/config.json, via SPOT_HINTA_* environment
           variables, or with the flags above (flags win over env, env
           wins over the config file).

data: public api.spot-hinta.fi API, no key needed.  Tomorrow's prices
appear once Nord Pool day-ahead results are published, usually early
afternoon Finnish time.

By Sajjad Taghilou, Espoo -- https://sajjadtaghilou.com
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spot-hinta",
        description=(
            "Finnish spot electricity (pörssisähkö) prices in your terminal: "
            "today and tomorrow, cheapest hours, and the all-in price "
            "including margin, grid transfer and electricity tax."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version", action="version", version=f"spot-hinta {__version__}"
    )

    days = parser.add_mutually_exclusive_group()
    days.add_argument("--today", action="store_true", help="show only today")
    days.add_argument(
        "--tomorrow",
        action="store_true",
        help="show only tomorrow (published early afternoon)",
    )

    parser.add_argument(
        "--cheapest",
        type=float,
        metavar="HOURS",
        help="show the cheapest HOURS of upcoming slots (e.g. 6, or 1.5)",
    )
    parser.add_argument(
        "--block",
        action="store_true",
        help="with --cheapest: one contiguous block instead of single slots",
    )
    parser.add_argument(
        "--include-past",
        action="store_true",
        help="with --cheapest: also consider slots that already started",
    )
    parser.add_argument(
        "--hourly",
        action="store_true",
        help="average 15-minute slots into hourly prices",
    )
    parser.add_argument(
        "--json", action="store_true", help="output JSON for scripting"
    )
    parser.add_argument(
        "--spot-only",
        action="store_true",
        help="hide the all-in column, show spot prices only",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="disable ANSI colours (also honoured: NO_COLOR env var)",
    )

    pricing = parser.add_argument_group(
        "all-in pricing (c/kWh incl. VAT; defaults are examples)"
    )
    pricing.add_argument("--margin", type=float, metavar="C",
                         help="retailer margin, e.g. 0.49")
    pricing.add_argument("--transfer-day", type=float, metavar="C",
                         help="grid transfer day rate, e.g. 3.90")
    pricing.add_argument("--transfer-night", type=float, metavar="C",
                         help="grid transfer night rate, e.g. 1.90")
    pricing.add_argument("--tax", type=float, metavar="C",
                         help="electricity tax (sähkövero), e.g. 2.80")
    pricing.add_argument("--night", metavar="HH-HH",
                         help="night-transfer window, e.g. 22-07 (default)")
    pricing.add_argument("--config", type=Path, metavar="PATH",
                         help="config file (default ~/.config/spot-hinta/config.json)")
    pricing.add_argument("--no-config", action="store_true",
                         help="ignore the config file")

    parser.add_argument(
        "--file",
        type=Path,
        metavar="PATH",
        help="read a saved api.spot-hinta.fi JSON response instead of fetching",
    )
    return parser


def _now() -> datetime:
    if HELSINKI is not None:
        return datetime.now(HELSINKI)
    return datetime.now().astimezone()


def _filter_days(
    slots: list[Slot], *, today: bool, tomorrow: bool, now: datetime
) -> list[Slot]:
    if today:
        return [s for s in slots if s.start.date() == now.date()]
    if tomorrow:
        target = now.date() + timedelta(days=1)
        return [s for s in slots if s.start.date() == target]
    return slots


def run(
    args: argparse.Namespace,
    *,
    now: datetime | None = None,
    fetch=fetch_slots,
    out=None,
    err=None,
) -> int:
    """Execute parsed arguments.  ``fetch``/``now`` are injectable for tests."""
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    now = now if now is not None else _now()

    overrides: dict[str, object] = {
        "margin_c": args.margin,
        "transfer_day_c": args.transfer_day,
        "transfer_night_c": args.transfer_night,
        "electricity_tax_c": args.tax,
    }
    try:
        if args.night:
            start, end = parse_night_window(args.night)
            overrides["night_start_hour"] = start
            overrides["night_end_hour"] = end
        config: PricingConfig = load_config(
            args.config, use_file=not args.no_config, overrides=overrides
        )
        slots = (
            load_slots_from_file(args.file) if args.file else fetch()
        )
    except (ValueError, FetchError) as exc:
        print(f"spot-hinta: {exc}", file=err)
        return 2

    slots = _filter_days(slots, today=args.today, tomorrow=args.tomorrow, now=now)
    if args.hourly:
        slots = aggregate_hourly(slots)

    if not slots:
        if args.tomorrow:
            message = (
                "Tomorrow's prices are not published yet. Nord Pool "
                "day-ahead results usually appear in the early afternoon "
                "Finnish time -- try again after ~14:00."
            )
        else:
            message = "No price data available for the requested day."
        if args.json:
            print('{"days": []}' if not args.cheapest else '{"cheapest": null}', file=out)
        print(f"spot-hinta: {message}", file=err)
        return 1

    colour = (
        not args.no_color
        and "NO_COLOR" not in os.environ
        and getattr(out, "isatty", lambda: False)()
    )

    if args.cheapest is not None:
        candidates = slots
        if not args.include_past:
            candidates = [s for s in slots if s.end > now]
        try:
            chosen = (
                cheapest_block(candidates, args.cheapest, config)
                if args.block
                else cheapest_slots(candidates, args.cheapest, config)
            )
        except ValueError as exc:
            print(f"spot-hinta: {exc}", file=err)
            return 2
        if args.json:
            out.write(
                cheapest_to_json(
                    chosen, config, hours=args.cheapest, block=args.block, now=now
                )
            )
        else:
            out.write(
                render_cheapest(
                    chosen,
                    config,
                    hours=args.cheapest,
                    block=args.block,
                    now=now,
                    colour=colour,
                )
            )
        return 0

    if args.json:
        out.write(days_to_json(slots, config, now=now))
    else:
        out.write(
            render_days(
                slots,
                config,
                now=now,
                colour=colour,
                show_all_in=not args.spot_only,
            )
        )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.block and args.cheapest is None:
        parser.error("--block only makes sense together with --cheapest HOURS")
    try:
        return run(args)
    except BrokenPipeError:  # e.g. `spot-hinta | head`
        try:
            sys.stdout.close()
        except OSError:
            pass
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
