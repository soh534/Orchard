"""S&P 500 single-stock universe with explicit survivorship accounting.

We cannot buy point-in-time membership data yet, so instead of pretending the
bias away, we bound it: the dataset holds all current members plus every
ex-member of the last 5 years that still trades, and holes() names exactly
who is missing from any test window and why. Rule of thumb from the change
log: a window up to ~2 years has ~2% holes, nearly all acquisitions (which
leave at a premium — excluding them biases results DOWN, the safe direction).
Collapses (SIVB, FRC 2023) are unfetchable on free data: windows reaching
them are NOT honest and need paid point-in-time data (Norgate).
"""

from io import StringIO
from pathlib import Path

import pandas as pd

from .data import DATA_DIR

WIKI_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
GONE_WORDS = ["acquir", "merg", "bankrupt", "private", "bought", "takeover", "purchase"]


def fetch_membership() -> None:
    """Refresh members + change log from Wikipedia into data/."""
    import requests

    html = requests.get(WIKI_URL, headers={"User-Agent": "Mozilla/5.0"}).text
    members, changes = pd.read_html(StringIO(html))[:2]
    changes.columns = ["date", "added_ticker", "added_name", "removed_ticker", "removed_name", "reason"]
    changes["date"] = pd.to_datetime(changes["date"], errors="coerce")
    changes = changes.dropna(subset=["date"]).sort_values("date", ascending=False)
    DATA_DIR.mkdir(exist_ok=True)
    members.to_csv(DATA_DIR / "sp500_members.csv", index=False)
    changes.to_csv(DATA_DIR / "sp500_changes.csv", index=False)


def fetch_prices(start: str = "2010-01-01") -> None:
    """Download daily closes for current members + recent demoted ex-members."""
    import yfinance as yf

    members = pd.read_csv(DATA_DIR / "sp500_members.csv")
    changes = load_changes()
    recent = changes[changes["date"] >= changes["date"].max() - pd.DateOffset(years=5)]
    removed = recent[recent["removed_ticker"].notna()]
    demoted = removed[~removed["reason"].str.lower().str.contains("|".join(GONE_WORDS), na=False)]
    tickers = sorted(
        set(members["Symbol"].str.replace(".", "-", regex=False))
        | set(demoted["removed_ticker"].str.replace(".", "-", regex=False))
    )
    raw = yf.download(tickers, start=start, auto_adjust=True, progress=False, threads=True)
    closes = raw["Close"].sort_index()
    closes = closes[closes.columns[closes.notna().sum() > 100]]
    closes.to_parquet(DATA_DIR / "sp500_closes.parquet")


def load_closes() -> pd.DataFrame:
    return pd.read_parquet(DATA_DIR / "sp500_closes.parquet")


def load_changes() -> pd.DataFrame:
    return pd.read_csv(DATA_DIR / "sp500_changes.csv", parse_dates=["date"])


def holes(window_start: str, window_end: str | None = None) -> pd.DataFrame:
    """Who was a member during the window but is absent from our data, and why.

    Returns one row per removal in the window with a `kind` column:
    'alive (in data)', 'alive (unfetched)', or 'GONE (delisted)'. Inspect this
    BEFORE trusting any backtest over the window.
    """
    changes = load_changes()
    closes = load_closes()
    end = pd.Timestamp(window_end) if window_end else changes["date"].max()
    rem = changes[changes["removed_ticker"].notna()]
    rem = rem[(rem["date"] >= pd.Timestamp(window_start)) & (rem["date"] <= end)].copy()

    def classify(row):
        if str(row["removed_ticker"]).replace(".", "-") in closes.columns:
            return "alive (in data)"
        if any(w in str(row["reason"]).lower() for w in GONE_WORDS):
            return "GONE (delisted)"
        return "alive (unfetched)"

    rem["kind"] = rem.apply(classify, axis=1)
    return rem[["date", "removed_ticker", "removed_name", "reason", "kind"]]
