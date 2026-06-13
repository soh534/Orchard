"""Book definitions: the two paper portfolios run by run_daily.

Each book = a name, a price frame (with a BIL cash column), a per-date eligible
universe, and a concentration (top_n). The decision logic itself is shared
(champion.decide) — books differ only in menu and concentration.
"""

import pandas as pd

from .data import DATA_DIR, UNIVERSE, PriceStore

MIN_HISTORY = 253  # trading days needed before a name is eligible (momentum window)


def _cash_series(index):
    """BIL (T-bills) closes, borrowed from the ETF dataset, aligned to index."""
    etf = pd.read_parquet(DATA_DIR / "daily_closes.parquet")
    return etf["BIL"].reindex(index).ffill().bfill()


def etf_book():
    closes = PriceStore().closes.dropna(how="all")
    return {
        "name": "v5",
        "label": "ETF v5 (conservative)",
        "closes": closes,
        "universe": lambda asof: list(UNIVERSE),
        "top_n": 5,
    }


def stock_book():
    closes = pd.read_parquet(DATA_DIR / "sp500_closes.parquet").copy()
    if "BIL" not in closes.columns:
        closes["BIL"] = _cash_series(closes.index)
    members = (
        pd.read_csv(DATA_DIR / "sp500_members.csv")["Symbol"]
        .str.replace(".", "-", regex=False).tolist()
    )
    members = [m for m in members if m in closes.columns]

    def universe(asof):
        hist = closes.loc[:asof]
        return [m for m in members if hist[m].notna().sum() >= MIN_HISTORY]

    return {
        "name": "v5_aggressive",
        "label": "v5-aggressive (stocks, top 10)",
        "closes": closes,
        "universe": universe,
        "top_n": 10,
    }


def all_books():
    return [etf_book(), stock_book()]
