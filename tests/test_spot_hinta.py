"""Tests for spot-hinta.  No network: fetch is always mocked/fixture-based.

Run from the repo root:

    PYTHONPATH=src python3 -m unittest discover -s tests -v
"""

import io
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from spot_hinta import cli  # noqa: E402
from spot_hinta.config import load_config, parse_night_window  # noqa: E402
from spot_hinta.core import (  # noqa: E402
    PricingConfig,
    Slot,
    aggregate_hourly,
    cheapest_block,
    cheapest_slots,
    group_by_day,
    parse_slots,
    ranks,
)
from spot_hinta.render import cheapest_to_json, days_to_json, render_days  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"
TZ = timezone(timedelta(hours=2))
NOW = datetime(2026, 12, 23, 10, 30, tzinfo=TZ)

CONFIG = PricingConfig(
    margin_c=0.50,
    transfer_day_c=4.00,
    transfer_night_c=2.00,
    electricity_tax_c=2.80,
    night_start_hour=22,
    night_end_hour=7,
)


def load_fixture(name):
    return parse_slots(json.loads((FIXTURES / name).read_text()))


def make_slot(hour, spot_with_tax_c, minute=0, day=23):
    return Slot(
        start=datetime(2026, 12, day, hour, minute, tzinfo=TZ),
        spot_no_tax_c=spot_with_tax_c / 1.255,
        spot_with_tax_c=spot_with_tax_c,
        duration=timedelta(hours=1),
    )


class ParsingTest(unittest.TestCase):
    def test_hourly_fixture(self):
        slots = load_fixture("sample_hourly.json")
        self.assertEqual(len(slots), 24)
        self.assertEqual(slots[0].duration, timedelta(hours=1))
        # EUR/kWh in the API becomes c/kWh internally.
        self.assertAlmostEqual(slots[0].spot_no_tax_c, 6.10)
        self.assertAlmostEqual(slots[0].spot_with_tax_c, 6.10 * 1.255, places=3)
        self.assertEqual(slots[0].start.hour, 0)
        self.assertEqual(slots[-1].start.hour, 23)

    def test_quarter_hourly_fixture(self):
        slots = load_fixture("sample_quarter_hourly.json")
        self.assertEqual(len(slots), 96)
        self.assertEqual(slots[0].duration, timedelta(minutes=15))
        self.assertEqual(slots[1].start.minute, 15)

    def test_unsorted_input_is_sorted_and_deduplicated(self):
        payload = json.loads((FIXTURES / "sample_hourly.json").read_text())
        shuffled = list(reversed(payload)) + [payload[0]]
        slots = parse_slots(shuffled)
        self.assertEqual(len(slots), 24)
        self.assertEqual([s.start for s in slots], sorted(s.start for s in slots))

    def test_malformed_payloads_raise(self):
        for bad in ([], {}, [{"DateTime": "2026-12-23T00:00:00+02:00"}],
                    [{"DateTime": "not-a-date", "PriceNoTax": 1, "PriceWithTax": 2}],
                    [{"DateTime": "2026-12-23T00:00:00", "PriceNoTax": 1,
                      "PriceWithTax": 2}]):  # no timezone
            with self.assertRaises(ValueError, msg=repr(bad)):
                parse_slots(bad)

    def test_group_by_day_across_midnight(self):
        payload = json.loads((FIXTURES / "sample_hourly.json").read_text())
        tomorrow = [dict(e, DateTime=e["DateTime"].replace("-23T", "-24T"))
                    for e in payload]
        days = group_by_day(parse_slots(payload + tomorrow))
        self.assertEqual(len(days), 2)
        self.assertEqual([len(s) for _, s in days], [24, 24])


class AllInPriceTest(unittest.TestCase):
    def test_day_price(self):
        slot = make_slot(12, 10.0)  # midday: day transfer
        self.assertAlmostEqual(CONFIG.all_in_c(slot), 10.0 + 0.50 + 4.00 + 2.80)

    def test_night_price(self):
        slot = make_slot(3, 10.0)  # 03:00: night transfer
        self.assertAlmostEqual(CONFIG.all_in_c(slot), 10.0 + 0.50 + 2.00 + 2.80)

    def test_night_window_boundaries(self):
        # Window 22-07: start inclusive, end exclusive.
        self.assertFalse(CONFIG.is_night(datetime(2026, 12, 23, 21, 59, tzinfo=TZ)))
        self.assertTrue(CONFIG.is_night(datetime(2026, 12, 23, 22, 0, tzinfo=TZ)))
        self.assertTrue(CONFIG.is_night(datetime(2026, 12, 23, 0, 0, tzinfo=TZ)))
        self.assertTrue(CONFIG.is_night(datetime(2026, 12, 23, 6, 59, tzinfo=TZ)))
        self.assertFalse(CONFIG.is_night(datetime(2026, 12, 23, 7, 0, tzinfo=TZ)))

    def test_same_day_night_window(self):
        config = PricingConfig(night_start_hour=1, night_end_hour=5)
        self.assertTrue(config.is_night(datetime(2026, 12, 23, 3, tzinfo=TZ)))
        self.assertFalse(config.is_night(datetime(2026, 12, 23, 23, tzinfo=TZ)))

    def test_negative_spot_price(self):
        slot = make_slot(13, -2.0)  # negative prices happen on windy days
        self.assertAlmostEqual(CONFIG.all_in_c(slot), -2.0 + 0.50 + 4.00 + 2.80)


class CheapestTest(unittest.TestCase):
    def setUp(self):
        self.hourly = load_fixture("sample_hourly.json")

    def test_cheapest_individual_slots(self):
        chosen = cheapest_slots(self.hourly, 3, CONFIG)
        self.assertEqual([s.start.hour for s in chosen], [2, 3, 4])
        # Returned in time order, not price order.
        self.assertEqual([s.start for s in chosen],
                         sorted(s.start for s in chosen))

    def test_cheapest_block(self):
        chosen = cheapest_block(self.hourly, 3, CONFIG)
        self.assertEqual([s.start.hour for s in chosen], [2, 3, 4])

    def test_block_differs_from_individual_slots(self):
        # Cheap hours scattered around one expensive hour: the block
        # must avoid it, individual slots need not.
        slots = [make_slot(h, p) for h, p in
                 enumerate([1, 50, 1, 50, 5, 5, 5, 5])]
        individual = cheapest_slots(slots, 3, CONFIG)
        block = cheapest_block(slots, 3, CONFIG)
        self.assertEqual([s.start.hour for s in individual], [0, 2, 4])
        self.assertEqual([s.start.hour for s in block], [4, 5, 6])

    def test_block_can_cross_midnight(self):
        slots = ([make_slot(h, 9.0) for h in range(20, 24)]
                 + [make_slot(h, 1.0, day=24) for h in range(0, 4)])
        slots[3] = make_slot(23, 1.0)
        chosen = cheapest_block(slots, 3, CONFIG)
        self.assertEqual([(s.start.day, s.start.hour) for s in chosen],
                         [(23, 23), (24, 0), (24, 1)])

    def test_quarter_hourly_cheapest_hours(self):
        quarter = load_fixture("sample_quarter_hourly.json")
        chosen = cheapest_slots(quarter, 1.5, CONFIG)
        self.assertEqual(len(chosen), 6)  # 1.5 h = six 15-min slots
        block = cheapest_block(quarter, 2, CONFIG)
        self.assertEqual(len(block), 8)
        for a, b in zip(block, block[1:]):
            self.assertEqual(b.start - a.start, timedelta(minutes=15))

    def test_cheapest_rejects_impossible_requests(self):
        with self.assertRaises(ValueError):
            cheapest_slots(self.hourly, 25, CONFIG)  # more than a day
        with self.assertRaises(ValueError):
            cheapest_block(self.hourly, 0, CONFIG)
        quarter = load_fixture("sample_quarter_hourly.json")
        with self.assertRaises(ValueError):
            cheapest_slots(quarter, 0.1, CONFIG)  # not a whole number of slots

    def test_ranking(self):
        day_ranks = ranks(self.hourly, CONFIG)
        cheapest = min(self.hourly, key=lambda s: CONFIG.all_in_c(s))
        priciest = max(self.hourly, key=lambda s: CONFIG.all_in_c(s))
        self.assertEqual(day_ranks[cheapest.start], 1)
        self.assertEqual(day_ranks[priciest.start], 24)
        self.assertEqual(sorted(day_ranks.values()), list(range(1, 25)))


class AggregationTest(unittest.TestCase):
    def test_quarter_to_hourly_average(self):
        quarter = load_fixture("sample_quarter_hourly.json")
        hourly = aggregate_hourly(quarter)
        self.assertEqual(len(hourly), 24)
        self.assertTrue(all(s.duration == timedelta(hours=1) for s in hourly))
        first_four = quarter[:4]
        self.assertAlmostEqual(
            hourly[0].spot_with_tax_c,
            sum(s.spot_with_tax_c for s in first_four) / 4,
        )

    def test_hourly_input_unchanged(self):
        hourly = load_fixture("sample_hourly.json")
        self.assertEqual(aggregate_hourly(hourly), hourly)


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        config = load_config(use_file=False, env={})
        self.assertEqual(config, PricingConfig())

    def test_env_overrides_defaults_and_cli_overrides_env(self):
        env = {"SPOT_HINTA_MARGIN_C": "0.49", "SPOT_HINTA_NIGHT_START": "23"}
        config = load_config(use_file=False, env=env)
        self.assertEqual(config.margin_c, 0.49)
        self.assertEqual(config.night_start_hour, 23)
        config = load_config(use_file=False, env=env,
                             overrides={"margin_c": 0.35})
        self.assertEqual(config.margin_c, 0.35)

    def test_config_file(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(
                {"margin": 0.49, "transfer_day": 3.9, "night_window": "22-07"}))
            config = load_config(path, env={})
            self.assertEqual(config.margin_c, 0.49)
            self.assertEqual(config.transfer_day_c, 3.9)
            path.write_text(json.dumps({"nope": 1}))
            with self.assertRaises(ValueError):
                load_config(path, env={})

    def test_missing_explicit_config_is_an_error(self):
        with self.assertRaises(ValueError):
            load_config(Path("/nonexistent/config.json"), env={})

    def test_parse_night_window(self):
        self.assertEqual(parse_night_window("22-07"), (22, 7))
        self.assertEqual(parse_night_window("22:00-07:00"), (22, 7))
        for bad in ("22", "25-07", "22:30-07:00", "night"):
            with self.assertRaises(ValueError, msg=bad):
                parse_night_window(bad)


class OutputTest(unittest.TestCase):
    def setUp(self):
        self.hourly = load_fixture("sample_hourly.json")

    def test_json_shape(self):
        payload = json.loads(days_to_json(self.hourly, CONFIG, now=NOW))
        self.assertEqual(payload["source"],
                         "https://api.spot-hinta.fi/TodayAndDayForward")
        self.assertEqual(payload["config"]["night_window"], "22-07")
        (day,) = payload["days"]
        self.assertEqual(day["date"], "2026-12-23")
        self.assertEqual(len(day["slots"]), 24)
        slot = day["slots"][10]  # 10:00, contains NOW=10:30
        for key in ("start", "end", "spot_c_per_kwh", "all_in_c_per_kwh",
                    "rank", "is_current", "is_cheapest", "is_most_expensive",
                    "is_night"):
            self.assertIn(key, slot)
        self.assertTrue(slot["is_current"])
        self.assertEqual(sum(s["is_cheapest"] for s in day["slots"]), 1)
        self.assertEqual(sum(s["is_most_expensive"] for s in day["slots"]), 1)

    def test_cheapest_json_shape(self):
        chosen = cheapest_block(self.hourly, 3, CONFIG)
        payload = json.loads(
            cheapest_to_json(chosen, CONFIG, hours=3, block=True, now=NOW))
        self.assertTrue(payload["cheapest"]["block"])
        self.assertEqual(len(payload["cheapest"]["slots"]), 3)
        self.assertGreater(payload["cheapest"]["average_all_in_c_per_kwh"], 0)

    def test_table_marks_now_cheapest_and_priciest(self):
        text = render_days(self.hourly, CONFIG, now=NOW)
        self.assertIn("◀ now", text)
        self.assertIn("cheapest", text)
        self.assertIn("most expensive", text)
        self.assertIn("2026-12-23 (today)", text)
        self.assertIn("█", text)


class CliTest(unittest.TestCase):
    """End-to-end through cli.run with fetch mocked -- no network."""

    def run_cli(self, argv, slots=None):
        args = cli.build_parser().parse_args(argv)
        out, err = io.StringIO(), io.StringIO()
        code = cli.run(
            args,
            now=NOW,
            fetch=lambda: slots if slots is not None
            else load_fixture("sample_hourly.json"),
            out=out,
            err=err,
        )
        return code, out.getvalue(), err.getvalue()

    def test_default_table(self):
        code, out, _ = self.run_cli(["--no-config", "--no-color"])
        self.assertEqual(code, 0)
        self.assertIn("◀ now", out)

    def test_json_flag(self):
        code, out, _ = self.run_cli(["--no-config", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["days"][0]["slots"]), 24)

    def test_cheapest_upcoming_only(self):
        # NOW is 10:30, so the cheap night hours are in the past and
        # must not be offered for scheduling.
        code, out, _ = self.run_cli(
            ["--no-config", "--cheapest", "2", "--json"])
        self.assertEqual(code, 0)
        chosen = json.loads(out)["cheapest"]["slots"]
        self.assertTrue(all(s["start"] >= "2026-12-23T10:00" for s in chosen))

    def test_cheapest_include_past(self):
        code, out, _ = self.run_cli(
            ["--no-config", "--cheapest", "3", "--include-past"])
        self.assertEqual(code, 0)
        self.assertIn("02:00", out)

    def test_tomorrow_not_published(self):
        code, _, err = self.run_cli(["--no-config", "--tomorrow"])
        self.assertEqual(code, 1)
        self.assertIn("not published yet", err)

    def test_pricing_flags_reach_output(self):
        code, out, _ = self.run_cli(
            ["--no-config", "--json", "--margin", "0.35",
             "--night", "23-06"])
        self.assertEqual(code, 0)
        config = json.loads(out)["config"]
        self.assertEqual(config["margin_c_per_kwh"], 0.35)
        self.assertEqual(config["night_window"], "23-06")

    def test_file_input(self):
        code, out, _ = self.run_cli(
            ["--no-config", "--file", str(FIXTURES / "sample_hourly.json")])
        self.assertEqual(code, 0)
        self.assertIn("2026-12-23", out)


if __name__ == "__main__":
    unittest.main()
