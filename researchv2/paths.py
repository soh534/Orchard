"""Shared location for the downloaded Polygon cache.

Lives in a folder that both machines share, so both
machines share the cache automatically — no git (it's licensed data and would bloat
history), no re-download. ORCHARD_SHARED (env) names that folder on each
machine; falls back to a local dir if it isn't set.
"""

import os
from pathlib import Path

_od = os.environ.get("ORCHARD_SHARED")
CACHE_ROOT = (Path(_od) / "orchard_cache") if _od else (Path(__file__).resolve().parent / "_polycache")
AGGS = CACHE_ROOT / "aggs"     # daily OHLCV per ticker (+ SPY)
REF = CACHE_ROOT / "ref"       # name / shares / market cap / sector per ticker
FLOW = CACHE_ROOT / "flow"     # signed-flow tick results per ticker-day
MINUTE = CACHE_ROOT / "minute" # 1-minute OHLCV per ticker-month (volume profile / intraday candles)
EARN = CACHE_ROOT / "earn"     # 8-K item-2.02 (earnings-announcement) dates per ticker, from EDGAR
FIN = CACHE_ROOT / "fin"       # quarterly diluted EPS per ticker, from Polygon financials (-> P/E)
MONTHLY = CACHE_ROOT / "monthly"  # ~30y of monthly closes per ticker (Yahoo chart api; split-adjusted) — ONLY for ultra-long MAs (the kohtaro screens); Polygon's plan caps at 10y so it can't serve a 200-month MA
FUNDA = CACHE_ROOT / "funda"   # quarterly net-income anatomy per ticker (EDGAR XBRL: oi/interest/tax/other residual) — the Fund panel
for _d in (AGGS, REF, FLOW, MINUTE, EARN, FIN, MONTHLY, FUNDA):
    _d.mkdir(parents=True, exist_ok=True)
