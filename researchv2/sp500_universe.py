"""Survivorship-free S&P 500 universe + point-in-time membership.

Walks data/sp500_changes.csv backward from today's data/sp500_members.csv to know
who was in the index on any date (same logic as research/pit_membership.py, but
standalone — no price-parquet dependency, since we're sourcing prices from Polygon).
"""

from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _norm(s):
    return str(s).replace(".", "-").strip()


def _snapshots():
    members = pd.read_csv(DATA / "sp500_members.csv")
    changes = pd.read_csv(DATA / "sp500_changes.csv", parse_dates=["date"])
    current = set(members["Symbol"].map(_norm))
    snaps = {}                                   # change-date -> members just BEFORE that change
    for row in changes.sort_values("date", ascending=False).itertuples():
        snaps[row.date] = frozenset(current)
        if isinstance(row.added_ticker, str):
            current.discard(_norm(row.added_ticker))
        if isinstance(row.removed_ticker, str):
            current.add(_norm(row.removed_ticker))
    return members, sorted(snaps), snaps


_MEMBERS, _DATES, _SNAPS = _snapshots()
_TODAY = frozenset(_MEMBERS["Symbol"].map(_norm))


def members_asof(d):
    d = pd.Timestamp(d)
    i = np.searchsorted(_DATES, d, side="right")
    return _TODAY if i >= len(_DATES) else _SNAPS[_DATES[i]]


def universe(start="2018-01-01", end=None):
    """Every ticker that was a member at any point in [start, end]."""
    end = pd.Timestamp(end or pd.Timestamp.today())
    out = set(members_asof(end))
    for d in _DATES:
        if d >= pd.Timestamp(start):
            out |= set(_SNAPS[d])
    out |= set(members_asof(start))
    return sorted(out)


if __name__ == "__main__":
    u = universe()
    gone = [t for t in u if t not in _TODAY]
    print(f"survivorship-free universe (2018->now): {len(u)} tickers")
    print(f"  current members: {len(_TODAY)}")
    print(f"  former/delisted (in-window but not current): {len(gone)}")
    print(f"  examples gone: {sorted(gone)[:25]}")
