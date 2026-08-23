# Orchard

Stock market analyzer and trading research. You plant capital instead of seeds;
pruning — cutting losers early — is the discipline that keeps the healthy trees
fed. Successor to [Garden](https://github.com/the-owner/orchard2), an Android
automation framework, from which it inherits its architecture discipline: pure
decision layers validated by simulation before touching reality, verify-don't-
assume, crash-safe state, flight-recorder observability.

## What it is

A local web app over a self-provisioning market data store, plus a research
workspace for strategy design.

- **Treemap** of the S&P 500 or an expanded ~2,400-name universe (market-cap
  sized, return colored, live 15-minute-delayed frame during sessions), with
  co-movement clustering, point-in-time membership, and an events calendar.
- **Charts** at every resolution from 1-minute to monthly, one candle path,
  with server-computed indicators, volume profiles, own-moves lenses (÷SPY,
  ÷cluster, ÷pairwise), and a live forming bar during the session.
- **Strategy engine**: 17 registered strategies backtested server-side over
  point-in-time universes, with equity curves, drawdowns, a reconciled trade
  ledger, and an exit layer.
- **Fundamentals** from EDGAR XBRL only — revenue, net income, EPS per quarter,
  with a truth gate that drops inconsistent facts rather than serving them.

## Layout

```
app/            the server (serve.py) + the page (index.html) + the suites
library/        everything the app computes with:
                  data layer   — ingest, day store, minute store, fact stores,
                                 dataset build (Polygon + EDGAR + curated CSVs)
                  derivations  — candles, indicators, co-movement, profiles,
                                 the strategy engine
                  library/data — the curated, non-refetchable inputs (S&P
                                 membership + GICS history, subsectors, lists)
prototyping/    research code; may import library/, is never imported by it
lab/            research scratch
reports/        concluded studies' records (immutable evidence)
data/           legacy per-machine research caches (gitignored)
.local/         the machine's price store + derived caches (gitignored,
                rebuilt from sources; ORCHARD_LOCAL relocates it)
```

The dependency rule, enforced not decorative: **app → library ← prototyping**,
and the library imports neither.

## Running

```
app\launch.bat
```

starts the auto-reloading server on :8765 and opens the page. A cold machine
provisions itself: the whole-market day store (~2,170 sessions), every name's
reference facts, earnings dates and quarterly filings, then builds the dataset
— with an honest progress chip, resumable at any point. Needs a Polygon key in
`.env`; EDGAR needs nothing.

## Verification

Changes ship with the ritual: rigged cases with answers known by construction,
then a live check, then the real controls —

- `/?selftest=1` — ~50 checks driving the actual UI
- `/?parity=1` — ~130 recorded-fixture checks pinning server derivations,
  bit-exact for the strategy engine
- per-module rigs (`python library/ingest.py --selftest`, `factstore`,
  `daystore`, `candles --test`, …) and `app/cold_rig.py`, which runs the whole
  stack against an empty store and asserts it refuses or says so rather than
  rendering zeros

Standing laws: unknown ≠ zero, loading ≠ absent, no estimates, one source per
field, server computes / client renders.

## Status

The data layer and app are live daily-use tools. Strategy research is in
`prototyping/position_engine/` — rig-covered, 2026 in-sample only, with every
finding (positive and negative) recorded in its `FINDINGS.md`. Nothing trades
real money.
