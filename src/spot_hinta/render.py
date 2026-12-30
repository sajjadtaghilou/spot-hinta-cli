"""Terminal rendering and JSON serialisation."""

from __future__ import annotations

import json
from datetime import datetime
from statistics import mean
from typing import Sequence

from .core import PricingConfig, Slot, average_all_in, group_by_day, ranks

_GREEN = "\033[32m"
_RED = "\033[31m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_RESET = "\033[0m"

_BAR_WIDTH = 24
_FULL = "█"
_EMPTY = "░"


def _paint(text: str, colour: str, enabled: bool) -> str:
    return f"{colour}{text}{_RESET}" if enabled else text


def _bar(value: float, low: float, high: float) -> str:
    """A bar scaled between the day's low and high (negative-safe)."""
    if high <= low:
        filled = _BAR_WIDTH // 2
    else:
        filled = round((value - low) / (high - low) * _BAR_WIDTH)
    filled = max(0, min(_BAR_WIDTH, filled))
    return _FULL * filled + _EMPTY * (_BAR_WIDTH - filled)


def _slot_line(
    slot: Slot,
    config: PricingConfig,
    *,
    low: float,
    high: float,
    now: datetime,
    colour: bool,
    show_all_in: bool,
    cheapest_start: datetime,
    priciest_start: datetime,
) -> str:
    all_in = config.all_in_c(slot)
    scale_value = all_in if show_all_in else slot.spot_with_tax_c
    markers = []
    if slot.start == cheapest_start:
        markers.append(_paint("cheapest", _GREEN, colour))
    if slot.start == priciest_start:
        markers.append(_paint("most expensive", _RED, colour))
    if slot.contains(now):
        markers.append(_paint("◀ now", _BOLD, colour))
    night = _paint("night", _DIM, colour) if config.is_night(slot.start) else "     "
    all_in_col = f"{all_in:7.2f}" if show_all_in else "      -"
    line = (
        f"{slot.start:%H:%M}  {slot.spot_with_tax_c:7.2f}  {all_in_col}  "
        f"{_bar(scale_value, low, high)}  {night}"
    )
    if markers:
        line += "  " + ", ".join(markers)
    if slot.contains(now):
        line = _paint(line, _BOLD, colour) if not colour else line
    return line


def render_days(
    slots: Sequence[Slot],
    config: PricingConfig,
    *,
    now: datetime,
    colour: bool = False,
    show_all_in: bool = True,
) -> str:
    lines: list[str] = []
    for day, day_slots in group_by_day(slots):
        all_ins = [config.all_in_c(s) for s in day_slots]
        scale = all_ins if show_all_in else [s.spot_with_tax_c for s in day_slots]
        cheapest = min(day_slots, key=lambda s: config.all_in_c(s))
        priciest = max(day_slots, key=lambda s: config.all_in_c(s))
        current = next((s for s in day_slots if s.contains(now)), None)

        title = f"{day:%A %Y-%m-%d}"
        if day == now.date():
            title += " (today)"
        elif (day - now.date()).days == 1:
            title += " (tomorrow)"
        lines.append(_paint(title, _BOLD, colour))
        summary = (
            f"  spot avg {mean(s.spot_with_tax_c for s in day_slots):.2f} c/kWh"
            f"  ·  cheapest {cheapest.start:%H:%M} "
            f"({config.all_in_c(cheapest):.2f} c/kWh all-in)"
            f"  ·  most expensive {priciest.start:%H:%M} "
            f"({config.all_in_c(priciest):.2f} c/kWh all-in)"
        )
        if current is not None:
            summary += (
                f"  ·  now {config.all_in_c(current):.2f} c/kWh all-in"
            )
        lines.append(_paint(summary, _DIM, colour))
        lines.append("  time    spot   all-in  " + " " * _BAR_WIDTH + "  rate")
        lines.append("        c/kWh    c/kWh")
        for slot in day_slots:
            lines.append(
                "  "
                + _slot_line(
                    slot,
                    config,
                    low=min(scale),
                    high=max(scale),
                    now=now,
                    colour=colour,
                    show_all_in=show_all_in,
                    cheapest_start=cheapest.start,
                    priciest_start=priciest.start,
                )
            )
        lines.append("")
    if show_all_in:
        lines.append(
            _paint(
                "All-in = spot incl. VAT + margin "
                f"{config.margin_c:.2f} + transfer "
                f"{config.transfer_day_c:.2f}/{config.transfer_night_c:.2f} "
                f"(day/night {config.night_start_hour:02d}-{config.night_end_hour:02d}) "
                f"+ electricity tax {config.electricity_tax_c:.2f} c/kWh. "
                "Defaults are examples -- set your own contract values.",
                _DIM,
                colour,
            )
        )
    return "\n".join(lines).rstrip() + "\n"


def render_cheapest(
    chosen: Sequence[Slot],
    config: PricingConfig,
    *,
    hours: float,
    block: bool,
    now: datetime,
    colour: bool = False,
) -> str:
    kind = "contiguous block" if block else "individual slots"
    lines = [
        _paint(
            f"Cheapest {hours:g} h ({kind}), average all-in "
            f"{average_all_in(chosen, config):.2f} c/kWh:",
            _BOLD,
            colour,
        )
    ]
    if block and chosen:
        lines.append(
            f"  {chosen[0].start:%a %Y-%m-%d %H:%M} – {chosen[-1].end:%H:%M}"
        )
    for slot in chosen:
        marker = "  ◀ now" if slot.contains(now) else ""
        lines.append(
            f"  {slot.start:%a %H:%M}–{slot.end:%H:%M}  "
            f"spot {slot.spot_with_tax_c:6.2f}  "
            f"all-in {config.all_in_c(slot):6.2f} c/kWh{marker}"
        )
    return "\n".join(lines) + "\n"


def slot_to_dict(
    slot: Slot,
    config: PricingConfig,
    *,
    now: datetime,
    rank: int | None = None,
    cheapest_start: datetime | None = None,
    priciest_start: datetime | None = None,
) -> dict:
    return {
        "start": slot.start.isoformat(),
        "end": slot.end.isoformat(),
        "spot_c_per_kwh": round(slot.spot_with_tax_c, 5),
        "spot_no_tax_c_per_kwh": round(slot.spot_no_tax_c, 5),
        "all_in_c_per_kwh": round(config.all_in_c(slot), 5),
        "transfer_c_per_kwh": config.transfer_c(slot.start),
        "is_night": config.is_night(slot.start),
        "rank": rank,
        "api_rank": slot.api_rank,
        "is_current": slot.contains(now),
        "is_cheapest": slot.start == cheapest_start,
        "is_most_expensive": slot.start == priciest_start,
    }


def config_to_dict(config: PricingConfig) -> dict:
    return {
        "margin_c_per_kwh": config.margin_c,
        "transfer_day_c_per_kwh": config.transfer_day_c,
        "transfer_night_c_per_kwh": config.transfer_night_c,
        "electricity_tax_c_per_kwh": config.electricity_tax_c,
        "night_window": f"{config.night_start_hour:02d}-{config.night_end_hour:02d}",
    }


def days_to_json(
    slots: Sequence[Slot], config: PricingConfig, *, now: datetime
) -> str:
    days = []
    for day, day_slots in group_by_day(slots):
        day_ranks = ranks(day_slots, config)
        cheapest = min(day_slots, key=lambda s: config.all_in_c(s))
        priciest = max(day_slots, key=lambda s: config.all_in_c(s))
        days.append(
            {
                "date": day.isoformat(),
                "average_spot_c_per_kwh": round(
                    mean(s.spot_with_tax_c for s in day_slots), 5
                ),
                "average_all_in_c_per_kwh": round(
                    average_all_in(day_slots, config), 5
                ),
                "slots": [
                    slot_to_dict(
                        s,
                        config,
                        now=now,
                        rank=day_ranks[s.start],
                        cheapest_start=cheapest.start,
                        priciest_start=priciest.start,
                    )
                    for s in day_slots
                ],
            }
        )
    payload = {
        "generated_at": now.isoformat(),
        "source": "https://api.spot-hinta.fi/TodayAndDayForward",
        "config": config_to_dict(config),
        "days": days,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def cheapest_to_json(
    chosen: Sequence[Slot],
    config: PricingConfig,
    *,
    hours: float,
    block: bool,
    now: datetime,
) -> str:
    payload = {
        "generated_at": now.isoformat(),
        "source": "https://api.spot-hinta.fi/TodayAndDayForward",
        "config": config_to_dict(config),
        "cheapest": {
            "hours": hours,
            "block": block,
            "average_all_in_c_per_kwh": round(average_all_in(chosen, config), 5),
            "average_spot_c_per_kwh": round(
                mean(s.spot_with_tax_c for s in chosen), 5
            )
            if chosen
            else None,
            "slots": [slot_to_dict(s, config, now=now) for s in chosen],
        },
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
