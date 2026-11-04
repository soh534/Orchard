"""Survivorship-free S&P 500 universe + point-in-time membership.

Reads the STORE's mirror of the curated CSVs (paths.MEMBERS — the ingest copies data/sp500_*.csv there, sha-stamped;
this module never reads the repo file: the store is the one place facts are read from). Walks the changes backward
from today's members to know
who was in the index on any date (same logic as research/pit_membership.py, but
standalone — no price-parquet dependency, since we're sourcing prices from Polygon).
"""

from pathlib import Path
import env                                               # before any native library: OpenBLAS reads its thread count as it loads (env.py)
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
from paths import MEMBERS as DATA   # the store's mirror of data/sp500_*.csv (written by ingest._mirror_members)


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


_CACHE = {}


def _load():
    """Read the store's mirror ON FIRST USE, not at import. A module that read a store file at IMPORT time made
    import ORDER a hidden dependency: on a machine whose mirror had not been written yet, every importer died
    (the cold rig caught this — build_dataset could not even be imported). The mirror has exactly one writer,
    ingest.ensure_members_mirror(), which every launch runs before anything derives from it; a reader that
    arrives first fails LOUDLY and says who writes it, instead of a bare FileNotFoundError from pandas."""
    if not _CACHE:
        if not (DATA / "sp500_members.csv").exists():
            raise RuntimeError(f"the S&P membership mirror is not in the store yet ({DATA}) — "
                               "researchv2/ingest.ensure_members_mirror() copies data/sp500_*.csv there; "
                               "the server runs it at launch, before anything reads it")
        m, d, s = _snapshots()
        _CACHE.update(members=m, dates=d, snaps=s, today=frozenset(m["Symbol"].map(_norm)))
    return _CACHE


def members_frame():
    """The curated members table (Symbol / Security / GICS Sector / CIK ...) — the ONE accessor; callers do not
    reach for a module global that may not be loaded yet."""
    return _load()["members"]


def members_asof(d):
    c = _load()
    d = pd.Timestamp(d)
    i = np.searchsorted(c["dates"], d, side="right")
    return c["today"] if i >= len(c["dates"]) else c["snaps"][c["dates"][i]]


def universe(start="2018-01-01", end=None):
    """Every ticker that was a member at any point in [start, end]."""
    c = _load()
    end = pd.Timestamp(end or pd.Timestamp.today())
    out = set(members_asof(end))
    for d in c["dates"]:
        if d >= pd.Timestamp(start):
            out |= set(c["snaps"][d])
    out |= set(members_asof(start))
    return sorted(out)


if __name__ == "__main__":
    u = universe()
    gone = [t for t in u if t not in _load()["today"]]
    print(f"survivorship-free universe (2018->now): {len(u)} tickers")
    print(f"  current members: {len(_load()['today'])}")
    print(f"  former/delisted (in-window but not current): {len(gone)}")
    print(f"  examples gone: {sorted(gone)[:25]}")
