"""Machine-LOCAL locations for the downloaded market data (the caches + the day store).

Per-machine, NEVER synced: a machine fetches and builds its own data, under the
(gitignored) .local/ beside its checkout. A sync of a multi-GB cache once left
half-built data mid-sync (the 2026-08-11 and 2026-07-21 incidents that forced the
completeness/collapse guards); the data is deterministic from the vendor's source,
so a machine that builds its own needs nothing from another.

ORCHARD_LOCAL (env) relocates the whole local root — the GARDEN_STATE_DIR pattern: a
cold-start rehearsal points it at an empty temp dir and the real store is untouched.
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = Path(os.environ.get("ORCHARD_LOCAL") or (ROOT / ".local")).resolve()
CACHE_ROOT = LOCAL / "cache"
REF = CACHE_ROOT / "ref"       # name / shares / market cap / sector / type per ticker
FLOW = CACHE_ROOT / "flow"     # signed-flow tick results per ticker-day
MINUTE = CACHE_ROOT / "minute" # 1-minute OHLCV (minutes.bin + manifest): volume profile / intraday candles
EARN = CACHE_ROOT / "earn"     # 8-K item-2.02 (earnings-announcement) dates per ticker, from EDGAR
FIN = CACHE_ROOT / "fin"       # quarterly diluted EPS per ticker, from Polygon financials (-> P/E)
MONTHLY = CACHE_ROOT / "monthly"  # ~30y of monthly closes per ticker (Yahoo chart api; split-adjusted) — ONLY for ultra-long MAs (the kohtaro screens); Polygon's plan caps at 10y so it can't serve a 200-month MA
FUNDA = CACHE_ROOT / "funda"   # quarterly net-income anatomy per ticker (EDGAR XBRL: oi/interest/tax/other residual) — the Fund panel
DAYS = LOCAL / "days"          # THE DAY STORE: the whole US market, one binary file per session ({date}.bin, see daystore.py) — the ONE price source dataset.bin is built from; owned by ingest.py
for _d in (REF, FLOW, MINUTE, EARN, FIN, MONTHLY, FUNDA, DAYS):
    _d.mkdir(parents=True, exist_ok=True)
