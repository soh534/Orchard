"""Refresh the market-explorer data IF it's stale, then leave it ready to open.

The launcher (launch.bat) runs this before opening index.html. It's cheap when
the data is already current (skips the download entirely) and refetches at most
once per calendar day, so opening the map is instant on a fresh day and only
pays the ~1-2 min download when there's genuinely a new session to pull.

Staleness = the parquet's last date is behind the most recent US session whose
4pm-ET close has passed. Holidays can't be detected without a market calendar,
so a once-a-day marker (.last_refresh) stops a holiday from triggering a refetch
on every single open.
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
    ignores holidays; the once-a-day marker absorbs that."""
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


def main() -> None:
    target = latest_expected_session()
    last = parquet_last()
    today = dt.date.today()
    marker = dt.date.fromisoformat(MARKER.read_text().strip()) if MARKER.exists() else None

    if last >= target:
        print(f"data current ({last}); opening.")
    elif marker == today:
        print(f"already refreshed today (data at {last}, likely a holiday); opening.")
    else:
        print(f"data stale ({last} < {target}); refreshing — this takes a minute...", flush=True)
        from orchard import sp500, data
        sp500.fetch_prices(start="2010-01-01")
        data.fetch()
        rebuild_datajs()
        MARKER.write_text(today.isoformat())
        print("refreshed; opening.")
        return

    if not (HERE / "data.js").exists():   # first run / deleted -> build from current parquet
        rebuild_datajs()


if __name__ == "__main__":
    main()
