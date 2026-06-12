"""Data layer: fetch daily history once, store as Parquet, serve lookahead-safe views.

All consumers go through PriceStore.window(asof) — it returns only rows dated
strictly on/before `asof`. That single choke point is the lookahead-bias firewall.
"""

from pathlib import Path

import pandas as pd
import yfinance as yf

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Universe: liquid, UNLEVERAGED ETFs, all trading since ~2007 so the backtest
# spans the GFC. Spans genuinely different bets: broad equity, regions,
# sectors, metals, energy, bonds, real estate.
UNIVERSE = [
    # broad US equity
    "SPY", "QQQ", "IWM", "DIA", "MDY",
    # international equity
    "EFA", "EEM", "EWJ", "EWG", "EWY", "EWT", "FXI", "EWZ",
    # US sectors
    "XLE", "XLF", "XLK", "XLV", "XLI", "XLP", "XLU", "XLY", "XLB",
    # metals & commodities
    "GLD", "SLV", "GDX", "USO", "DBC", "DBA",
    # bonds & real estate
    "TLT", "IEF", "LQD", "HYG", "TIP", "VNQ",
]

BENCHMARK = "SPY"   # the "average" that defines relative strength
CASH_PROXY = "BIL"  # 1-3 month T-bills; where failed-gate slots park

ALL_TICKERS = sorted(set(UNIVERSE + [BENCHMARK, CASH_PROXY]))


def fetch(tickers: list[str] | None = None, start: str = "2005-01-01") -> Path:
    """Download adjusted daily closes and persist one Parquet file."""
    tickers = tickers or ALL_TICKERS
    raw = yf.download(tickers, start=start, auto_adjust=True, progress=False)
    closes = raw["Close"].sort_index()
    DATA_DIR.mkdir(exist_ok=True)
    out = DATA_DIR / "daily_closes.parquet"
    closes.to_parquet(out)
    return out


class PriceStore:
    def __init__(self, path: Path | None = None):
        self.closes = pd.read_parquet(path or DATA_DIR / "daily_closes.parquet")

    def window(self, asof: pd.Timestamp) -> pd.DataFrame:
        """Daily closes knowable at the end of `asof`. The only sanctioned read."""
        return self.closes.loc[: pd.Timestamp(asof)]

    def month_ends(self, start=None, end=None) -> pd.DatetimeIndex:
        """Last trading day of each month in the stored history."""
        idx = self.closes.loc[start:end].index
        return pd.DatetimeIndex(idx.to_series().groupby(idx.to_period("M")).max())
