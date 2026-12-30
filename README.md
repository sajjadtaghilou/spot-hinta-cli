# spot-hinta-cli

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Zero dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)

Finnish spot electricity (**pörssisähkö**) prices in your terminal — today
and tomorrow, the cheapest hours to run the boiler, sauna or EV charger,
and the price you actually pay once margin, grid transfer and electricity
tax are added.

Zero dependencies, Python 3.10+, no API key. Data comes from the public
[api.spot-hinta.fi](https://api.spot-hinta.fi) API.

## Why

If you have a spot-price contract in Finland, the Nord Pool price changes
every 15 minutes — but the spot price is only part of your bill. On top of
it you pay your retailer's margin (*marginaali*), grid transfer
(*siirtomaksu*, often cheaper at night) and electricity tax (*sähkövero*).
A slot that looks cheap on spot price alone is not always the cheapest
all-in, especially around the day/night transfer boundary.

`spot-hinta` shows both numbers side by side, marks the current slot, and
answers the practical question directly: *when should this load run?*

## Quickstart

From a checkout of this repository (under a minute):

```bash
pipx install .          # or: pip install .
spot-hinta
```

No install at all also works:

```bash
PYTHONPATH=src python3 -m spot_hinta
```

## Example output

```console
$ spot-hinta --hourly
Wednesday 2026-12-23 (today)
  spot avg 8.82 c/kWh  ·  cheapest 03:00 (8.31 c/kWh all-in)  ·  most expensive 17:00 (24.37 c/kWh all-in)  ·  now 8.94 c/kWh all-in
  time    spot   all-in                            rate
        c/kWh    c/kWh
  00:00     7.66    12.96  ███████░░░░░░░░░░░░░░░░░  night
  01:00     5.27    10.57  ███░░░░░░░░░░░░░░░░░░░░░  night
  02:00     3.64     8.94  █░░░░░░░░░░░░░░░░░░░░░░░  night  ◀ now
  03:00     3.01     8.31  ░░░░░░░░░░░░░░░░░░░░░░░░  night  cheapest
  04:00     3.26     8.56  ░░░░░░░░░░░░░░░░░░░░░░░░  night
  05:00     3.89     9.19  █░░░░░░░░░░░░░░░░░░░░░░░  night
  06:00     6.02    11.32  █████░░░░░░░░░░░░░░░░░░░  night
  07:00     9.91    17.21  █████████████░░░░░░░░░░░░░
  08:00    13.05    20.35  ██████████████████░░░░░░
  09:00    12.05    19.35  ████████████████░░░░░░░░
  10:00    10.29    17.59  ██████████████░░░░░░░░░░
  11:00     9.29    16.59  ████████████░░░░░░░░░░░░
  12:00     8.53    15.83  ███████████░░░░░░░░░░░░░
  13:00     7.78    15.08  ██████████░░░░░░░░░░░░░░
  14:00     8.16    15.46  ███████████░░░░░░░░░░░░░
  15:00     9.79    17.09  █████████████░░░░░░░░░░░░░
  16:00    13.68    20.98  ███████████████████░░░░░
  17:00    17.07    24.37  ████████████████████████         most expensive
  18:00    16.06    23.36  ██████████████████████░░
  19:00    12.80    20.10  ██████████████████░░░░░░
  20:00    10.54    17.84  ██████████████░░░░░░░░░░
  21:00     8.66    15.96  ███████████░░░░░░░░░░░░░
  22:00     6.40    11.70  █████░░░░░░░░░░░░░░░░░░░  night
  23:00     4.77    10.07  ███░░░░░░░░░░░░░░░░░░░░░  night

All-in = spot incl. VAT + margin 0.50 + transfer 4.00/2.00 (day/night 22-07) + electricity tax 2.80 c/kWh. Defaults are examples -- set your own contract values.
```

Without `--hourly` you get the native 15-minute slots (96 per day).
Tomorrow is shown automatically once Nord Pool day-ahead prices are
published, usually in the early afternoon Finnish time.

## Usage

```bash
spot-hinta                        # today, plus tomorrow when published
spot-hinta --today                # only today
spot-hinta --tomorrow             # only tomorrow
spot-hinta --hourly               # average 15-min slots into hours
spot-hinta --spot-only            # hide the all-in column

spot-hinta --cheapest 6           # cheapest 6 upcoming hours, slot by slot
spot-hinta --cheapest 3 --block   # cheapest contiguous 3 h block
spot-hinta --cheapest 1.5         # fractional hours work too
spot-hinta --cheapest 6 --include-past   # also consider earlier slots

spot-hinta --json                 # machine-readable output
spot-hinta --help                 # everything else
```

`--cheapest` searches **upcoming** slots by default (including the slot
currently running), because that is what you can still schedule. Ranking
is by all-in price, so night-transfer slots get their real advantage.
A `--block` may cross midnight when tomorrow's prices are available —
exactly what you want for overnight EV charging:

```console
$ spot-hinta --cheapest 3 --block
Cheapest 3 h (contiguous block), average all-in 8.60 c/kWh:
  Wed 2026-12-23 02:00 – 05:00
  Wed 02:00–03:00  spot   3.64  all-in   8.94 c/kWh  ◀ now
  Wed 03:00–04:00  spot   3.01  all-in   8.31 c/kWh
  Wed 04:00–05:00  spot   3.26  all-in   8.56 c/kWh
```

### Scripting

```bash
# When does the cheapest 3 h block start?
spot-hinta --cheapest 3 --block --json | jq -r '.cheapest.slots[0].start'

# Current all-in price, for a status bar or home automation
spot-hinta --json | jq '.days[0].slots[] | select(.is_current) | .all_in_c_per_kwh'
```

JSON output contains, per day: the date, average spot and all-in prices,
and every slot with `start`, `end`, `spot_c_per_kwh`,
`spot_no_tax_c_per_kwh`, `all_in_c_per_kwh`, `transfer_c_per_kwh`,
`is_night`, `rank` (1 = cheapest that day, by all-in price), `api_rank`,
`is_current`, `is_cheapest` and `is_most_expensive`. With `--cheapest`
you get a `cheapest` object with `hours`, `block`,
`average_all_in_c_per_kwh` and the chosen `slots`. The effective pricing
config is echoed in every JSON response, so scripts can see exactly which
adders were used.

Exit codes: `0` success, `1` no data for the requested day (e.g.
tomorrow not published yet), `2` fetch/config/usage error.

## How the all-in price works

```
all-in = spot price incl. VAT
       + retailer margin        (myyntiyhtiön marginaali)
       + grid transfer          (siirtomaksu — day or night rate)
       + electricity tax        (sähkövero)
```

All adders are in **c/kWh including VAT**, exactly as printed on a Finnish
electricity bill. The night-transfer window defaults to **22:00–07:00**
(start inclusive, end exclusive: a slot starting 22:00 is night, a slot
starting 07:00 is day), which matches the common *yösiirto* product.
Negative spot prices are handled — on windy days the all-in price can
approach the transfer + tax floor.

> ⚠️ The built-in defaults are round-number **examples**, not any real
> contract. Set your own values (below) before trusting the all-in column.

## Configuration

Precedence: CLI flags > environment variables > config file > defaults.

| Setting | Default (example) | CLI flag | Env var | Config key |
|---|---|---|---|---|
| Retailer margin | 0.50 | `--margin` | `SPOT_HINTA_MARGIN_C` | `margin` |
| Transfer, day | 4.00 | `--transfer-day` | `SPOT_HINTA_TRANSFER_DAY_C` | `transfer_day` |
| Transfer, night | 2.00 | `--transfer-night` | `SPOT_HINTA_TRANSFER_NIGHT_C` | `transfer_night` |
| Electricity tax | 2.80 | `--tax` | `SPOT_HINTA_ELECTRICITY_TAX_C` | `electricity_tax` |
| Night window | 22-07 | `--night 22-07` | `SPOT_HINTA_NIGHT_START` / `SPOT_HINTA_NIGHT_END` | `night_window` |

Config file: `~/.config/spot-hinta/config.json`
(see [`examples/config.json`](examples/config.json)):

```json
{
  "margin": 0.49,
  "transfer_day": 3.90,
  "transfer_night": 1.90,
  "electricity_tax": 2.80,
  "night_window": "22-07"
}
```

One-off override without touching the file:

```bash
spot-hinta --margin 0.35 --transfer-day 3.90 --transfer-night 1.90
```

You will find your real numbers on your electricity bill or in your
retailer/grid operator's price list. The electricity tax depends on your
tax class; check the current rate rather than copying the example.

Colours are used when stdout is a terminal; disable with `--no-color` or
the standard `NO_COLOR` environment variable.

## Data source

`GET https://api.spot-hinta.fi/TodayAndDayForward` — a free public API,
no key or registration. It returns a JSON list of slots:

```json
[
  {"Rank": 96, "DateTime": "2026-12-23T00:00:00+02:00",
   "PriceNoTax": 0.06646, "PriceWithTax": 0.08341},
  ...
]
```

Prices are EUR/kWh; `PriceWithTax` includes Finnish VAT. Slots are
currently 15 minutes (96/day, 192 once tomorrow is published); hourly
data in the same shape is handled too — slot length is inferred from the
spacing. `--file PATH` reads a saved API response instead of fetching,
which is handy offline and in tests.

This tool is not affiliated with api.spot-hinta.fi; please be a good
citizen and don't hammer their API. One run = one request.

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Tests use only the standard library (`unittest`), run against fixtures in
`tests/fixtures/`, and never touch the network — the fetch function is
injected/mocked. Layout:

```
src/spot_hinta/
  core.py     parsing, all-in pricing, cheapest slots/block (pure, tested)
  config.py   defaults < config file < env < CLI flags
  api.py      api.spot-hinta.fi fetching
  render.py   terminal table + JSON output
  cli.py      argparse front end
```

## License

MIT — see [LICENSE](LICENSE).

Built by [Sajjad Taghilou](https://sajjadtaghilou.com), Espoo, Finland.
