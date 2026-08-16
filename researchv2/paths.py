"""Machine-LOCAL location for the downloaded Polygon cache.

Per-machine, NEVER synced: a machine fetches and builds its own data, under the
(gitignored) .local/ beside its checkout. A sync of a multi-GB cache once left
half-built data mid-sync (the 2026-08-11 and 2026-07-21 incidents that forced the
completeness/collapse guards); the data is deterministic from the vendor's source,
so a machine that builds its own needs nothing from another.
"""

from pathlib import Path

CACHE_ROOT = Path(__file__).resolve().parent.parent / ".local" / "cache"
AGGS = CACHE_ROOT / "aggs"     # daily OHLCV per ticker (+ SPY)
REF = CACHE_ROOT / "ref"       # name / shares / market cap / sector per ticker
FLOW = CACHE_ROOT / "flow"     # signed-flow tick results per ticker-day
MINUTE = CACHE_ROOT / "minute" # 1-minute OHLCV per ticker-month (volume profile / intraday candles)
EARN = CACHE_ROOT / "earn"     # 8-K item-2.02 (earnings-announcement) dates per ticker, from EDGAR
FIN = CACHE_ROOT / "fin"       # quarterly diluted EPS per ticker, from Polygon financials (-> P/E)
MONTHLY = CACHE_ROOT / "monthly"  # ~30y of monthly closes per ticker (Yahoo chart api; split-adjusted) — ONLY for ultra-long MAs (the kohtaro screens); Polygon's plan caps at 10y so it can't serve a 200-month MA
FUNDA = CACHE_ROOT / "funda"   # quarterly net-income anatomy per ticker (EDGAR XBRL: oi/interest/tax/other residual) — the Fund panel
GROUPED = CACHE_ROOT.parent / "grouped"   # the WHOLE US market, one grouped-daily response per session ({date}.json) — the complete-universe source of dataset.bin; filled by the daily refresh (new sessions + the settle re-pull) and by grouped_backfill.py for history
for _d in (AGGS, REF, FLOW, MINUTE, EARN, FIN, MONTHLY, FUNDA, GROUPED):
    _d.mkdir(parents=True, exist_ok=True)
