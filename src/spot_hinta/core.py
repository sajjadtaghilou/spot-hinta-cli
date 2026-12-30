"""Core logic for spot-hinta: parsing, pricing and cheapest-slot search.

Everything in this module is pure and network-free so it can be unit
tested against fixtures.  Prices from the API are EUR/kWh; internally
this package works in cents per kWh (c/kWh), which is how Finnish
electricity bills present prices.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import mean
from typing import Iterable, Sequence


@dataclass(frozen=True)
class Slot:
    """One priced time slot (15 minutes or one hour)."""

    start: datetime
    spot_no_tax_c: float  # c/kWh, excluding VAT
    spot_with_tax_c: float  # c/kWh, including VAT
    api_rank: int | None = None  # rank reported by the API, if any
    duration: timedelta = timedelta(minutes=15)

    @property
    def end(self) -> datetime:
        return self.start + self.duration

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment < self.end


@dataclass(frozen=True)
class PricingConfig:
    """Adders that turn a spot price into an all-in price.

    All values are c/kWh *including VAT*, exactly as they appear on a
    Finnish electricity bill.  The defaults are round-number examples,
    not any real contract -- set your own (see README).
    """

    margin_c: float = 0.50  # retailer margin (myyntiyhtiön marginaali)
    transfer_day_c: float = 4.00  # grid transfer, day rate (siirto, päivä)
    transfer_night_c: float = 2.00  # grid transfer, night rate (siirto, yö)
    electricity_tax_c: float = 2.80  # electricity tax (sähkövero)
    night_start_hour: int = 22  # night window starts (inclusive)
    night_end_hour: int = 7  # night window ends (exclusive)

    def is_night(self, moment: datetime) -> bool:
        """True if ``moment`` falls in the night-transfer window.

        The window may wrap past midnight (the usual 22-07 case) or be
        a plain same-day range.  Start is inclusive, end exclusive, so
        with 22-07 a slot starting at 22:00 is night and a slot
        starting at 07:00 is day.
        """
        hour = moment.hour
        start, end = self.night_start_hour, self.night_end_hour
        if start == end:
            return False
        if start < end:
            return start <= hour < end
        return hour >= start or hour < end

    def transfer_c(self, moment: datetime) -> float:
        return self.transfer_night_c if self.is_night(moment) else self.transfer_day_c

    def all_in_c(self, slot: Slot) -> float:
        """All-in price of a slot: spot (incl. VAT) + margin + transfer + tax."""
        return (
            slot.spot_with_tax_c
            + self.margin_c
            + self.transfer_c(slot.start)
            + self.electricity_tax_c
        )


def parse_slots(payload: object) -> list[Slot]:
    """Parse the api.spot-hinta.fi JSON payload into sorted slots.

    Expected shape (a list, hourly or 15-minute entries)::

        [{"Rank": 1, "DateTime": "2026-12-23T02:45:00+02:00",
          "PriceNoTax": 0.0195, "PriceWithTax": 0.02447}, ...]

    Prices are EUR/kWh.  Slot duration is inferred from the spacing
    between consecutive entries, so both hourly and quarter-hourly
    feeds work.  Raises ``ValueError`` with a readable message on
    malformed input.
    """
    if not isinstance(payload, list) or not payload:
        raise ValueError("unexpected API response: expected a non-empty JSON list")

    raw: list[tuple[datetime, float, float, int | None]] = []
    for index, entry in enumerate(payload):
        if not isinstance(entry, dict):
            raise ValueError(f"unexpected API response: entry {index} is not an object")
        try:
            start = datetime.fromisoformat(str(entry["DateTime"]))
            no_tax = float(entry["PriceNoTax"]) * 100.0  # EUR -> cents
            with_tax = float(entry["PriceWithTax"]) * 100.0
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"unexpected API response: entry {index} is missing or has "
                f"invalid DateTime/PriceNoTax/PriceWithTax ({exc})"
            ) from exc
        if start.tzinfo is None:
            raise ValueError(f"unexpected API response: entry {index} has no timezone")
        rank = entry.get("Rank")
        raw.append((start, no_tax, with_tax, int(rank) if isinstance(rank, (int, float)) else None))

    raw.sort(key=lambda item: item[0])

    # Infer the slot length from the most common positive spacing.
    spacings = [
        (b[0] - a[0]) for a, b in zip(raw, raw[1:]) if b[0] > a[0]
    ]
    duration = min(spacings) if spacings else timedelta(hours=1)

    slots: list[Slot] = []
    seen: set[datetime] = set()
    for start, no_tax, with_tax, rank in raw:
        if start in seen:  # tolerate duplicates, keep the first
            continue
        seen.add(start)
        slots.append(
            Slot(
                start=start,
                spot_no_tax_c=no_tax,
                spot_with_tax_c=with_tax,
                api_rank=rank,
                duration=duration,
            )
        )
    return slots


def group_by_day(slots: Sequence[Slot]) -> list[tuple[object, list[Slot]]]:
    """Group sorted slots by calendar date (in the slots' own timezone)."""
    days: dict[object, list[Slot]] = {}
    for slot in slots:
        days.setdefault(slot.start.date(), []).append(slot)
    return [(day, days[day]) for day in sorted(days)]


def ranks(slots: Sequence[Slot], config: PricingConfig) -> dict[datetime, int]:
    """Rank slots by all-in price, 1 = cheapest. Ties keep time order."""
    ordered = sorted(slots, key=lambda s: (config.all_in_c(s), s.start))
    return {slot.start: i + 1 for i, slot in enumerate(ordered)}


def aggregate_hourly(slots: Sequence[Slot]) -> list[Slot]:
    """Average sub-hourly slots into hourly slots (no-op if already hourly)."""
    if not slots or all(s.duration >= timedelta(hours=1) for s in slots):
        return list(slots)
    buckets: dict[datetime, list[Slot]] = {}
    for slot in slots:
        hour = slot.start.replace(minute=0, second=0, microsecond=0)
        buckets.setdefault(hour, []).append(slot)
    return [
        Slot(
            start=hour,
            spot_no_tax_c=mean(s.spot_no_tax_c for s in group),
            spot_with_tax_c=mean(s.spot_with_tax_c for s in group),
            api_rank=None,
            duration=timedelta(hours=1),
        )
        for hour, group in sorted(buckets.items())
    ]


def _slots_for_hours(slots: Sequence[Slot], hours: float) -> int:
    if hours <= 0:
        raise ValueError("--cheapest hours must be positive")
    if not slots:
        return 0
    slot_hours = slots[0].duration.total_seconds() / 3600.0
    count = round(hours / slot_hours)
    if count < 1 or abs(count * slot_hours - hours) > 1e-9:
        raise ValueError(
            f"{hours} h does not divide evenly into "
            f"{int(slots[0].duration.total_seconds() // 60)}-minute slots"
        )
    return count


def cheapest_slots(
    slots: Sequence[Slot], hours: float, config: PricingConfig
) -> list[Slot]:
    """The cheapest individual slots totalling ``hours``, in time order."""
    count = _slots_for_hours(slots, hours)
    if count > len(slots):
        raise ValueError(
            f"asked for {hours} h but only {len(slots)} slots are available"
        )
    chosen = sorted(slots, key=lambda s: (config.all_in_c(s), s.start))[:count]
    return sorted(chosen, key=lambda s: s.start)


def cheapest_block(
    slots: Sequence[Slot], hours: float, config: PricingConfig
) -> list[Slot]:
    """The cheapest contiguous block of ``hours`` (e.g. for an EV charge).

    The block may cross midnight if the input contains both days.
    Gaps in the series break contiguity.
    """
    count = _slots_for_hours(slots, hours)
    if count > len(slots):
        raise ValueError(
            f"asked for a {hours} h block but only {len(slots)} slots are available"
        )
    prices = [config.all_in_c(s) for s in slots]
    best_start: int | None = None
    best_total = float("inf")
    for i in range(len(slots) - count + 1):
        window = slots[i : i + count]
        if any(
            b.start - a.start != a.duration for a, b in zip(window, window[1:])
        ):
            continue  # not contiguous
        total = sum(prices[i : i + count])
        if total < best_total:
            best_total, best_start = total, i
    if best_start is None:
        raise ValueError("no contiguous block of that length in the available data")
    return list(slots[best_start : best_start + count])


def average_all_in(slots: Iterable[Slot], config: PricingConfig) -> float:
    values = [config.all_in_c(s) for s in slots]
    return mean(values) if values else float("nan")
