"""Refresh the market-explorer data IF it's stale, then leave it ready to open.

launch.bat / serve.py run this before serving index.html. It's cheap when the
data is already current (skips the download), and refetches once whenever a
genuinely NEW session has appeared — so opening or hitting F5 always shows
current data without re-downloading on every load.

Staleness = the parquet's last date is behind the most recent US session whose
4pm-ET close has passed. Holidays can't be detected without a market calendar,
so if a refetch can't reach the target session, that target is recorded in
.last_refresh and we don't retry the SAME target until a newer session appears.
"""

import datetime as dt
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"
MARKER = HERE / ".last_refresh"
sys.path.insert(0, str(HERE.parent))   # repo root, so `from orchard import ...` works
# (HERE itself is sys.path[0] when run as a script, so `import build_data` works too)


def latest_expected_session() -> dt.date:
    """Most recent weekday whose US close (~4pm ET) has passed. Approximate —
    ignores holidays; the per-target marker absorbs that."""
    now_et = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=4)).replace(tzinfo=None)
    d = now_et.date()
    if now_et.hour < 16:                 # today's bar isn't final yet
        d -= dt.timedelta(days=1)
    while d.weekday() >= 5:               # Sat/Sun -> walk back to Friday
        d -= dt.timedelta(days=1)
    return d


def parquet_last() -> dt.date:
    return pd.read_parquet(DATA / "sp500_closes.parquet").index.max().date()


def rebuild_datajs() -> None:
    import build_data
    build_data.main()


def datajs_stale() -> bool:
    """data.js needs rebuilding if it's missing or OLDER than build_data.py — i.e.
    the builder changed (new field/metric, e.g. after a git pull) but data.js
    hasn't been regenerated yet. Rebuilding from the cached parquets is cheap."""
    dj, bd = HERE / "data.js", HERE / "build_data.py"
    return (not dj.exists()) or (bd.stat().st_mtime > dj.stat().st_mtime)


def main() -> None:
    target = latest_expected_session()
    last = parquet_last()
    marker = MARKER.read_text().strip() if MARKER.exists() else ""

    if last < target and marker != target.isoformat():
        # a newer session is available -> refetch everything + rebuild data.js
        print(f"data stale ({last} < {target}); refreshing — this takes a minute...", flush=True)
        from orchard import sp500, data
        sp500.fetch_prices(start="2010-01-01")
        data.fetch()
        rebuild_datajs()
        if parquet_last() < target:       # couldn't reach target (holiday/not posted) -> mark it tried
            MARKER.write_text(target.isoformat())
        print("refreshed; opening.")
        return

    # data is as current as available. Still rebuild data.js if the builder changed
    # or it's missing -> cheap (no refetch), and guarantees data.js has everything.
    if datajs_stale():
        print("rebuilding data.js (builder changed or missing; no refetch)...", flush=True)
        rebuild_datajs()
    else:
        print(f"data ready ({last}); opening.")


if __name__ == "__main__":
    main()
