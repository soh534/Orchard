"""Market-explorer DATA LAYER — assemble price matrix + metadata -> data.json.

The browser app (index.html) is metric-blind: it renders normalized numbers.
This builder is where the "providers" live — each metric self-sources its data:
  - price provider: daily closes from data/sp500_closes.parquet
  - market-cap provider: shares outstanding (yfinance fast_info, cached); the app
    computes market-cap-as-of-date = shares * close[date]
  - volume + money-flow providers: daily volume + the daily Money Flow Multiplier
    (MFM, the Accumulation/Distribution building block), from OHLCV (yfinance,
    cached in ohlcv.parquet). The app reads volume + MFM to compute, over the
    chosen window: dollar volume (= sum volume*close), CMF (= sum(MFM*vol)/sum vol),
    and dollar net-flow (= sum MFM*vol*close).
  - sector/name provider: data/sp500_members.csv

v1: S&P 500, daily granularity. `granularity` is a parameter even though only
"daily" is implemented — adding 1-min/hourly later is a new branch here, with
ZERO change to the app.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import yfinance as yf

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data"          # ../data  (viz/ is a top-level folder)
START = "2018-01-01"                  # trim for a snappy v1; widen later
GRANULARITY = "daily"                 # only one implemented; the parameter exists


def load_prices():
    px = pd.read_parquet(DATA / "sp500_closes.parquet").loc[START:]
    return px.dropna(axis=1, how="all")


def load_meta():
    m = pd.read_csv(DATA / "sp500_members.csv")
    m["Symbol"] = m["Symbol"].str.replace(".", "-", regex=False)
    return m.set_index("Symbol")


def load_spy() -> pd.Series:
    return pd.read_parquet(DATA / "daily_closes.parquet")["SPY"].loc[START:].dropna()


def drawdown_episodes(s: pd.Series, thresh: float = 0.10) -> list[dict]:
    """Peak->trough windows where SPY fell >= thresh from a high. Computed from
    data (never hardcoded) so the timeline shading stays correct as data grows."""
    dd = s / s.cummax() - 1
    eps, in_ep, last_peak = [], False, s.index[0]
    for date, val in dd.items():
        if val >= -1e-9:
            last_peak = date
            if in_ep:
                if trough <= -thresh:
                    eps.append((start, trough_date, trough))
                in_ep = False
        else:
            if not in_ep:
                in_ep, start, trough, trough_date = True, last_peak, val, date
            elif val < trough:
                trough, trough_date = val, date
    if in_ep and trough <= -thresh:
        eps.append((start, trough_date, trough))
    return [{"s": st.strftime("%Y-%m-%d"), "t": tr.strftime("%Y-%m-%d"),
             "dep": round(float(d), 3)} for st, tr, d in eps]


def fetch_fundamentals(tickers):
    """Shares outstanding + current market cap per ticker (cached one-time)."""
    cache = HERE / "fundamentals.json"
    if cache.exists():
        return json.loads(cache.read_text())

    def one(t):
        try:
            fi = yf.Ticker(t).fast_info
            return t, {"mcap": float(fi.market_cap), "shares": float(fi.shares)}
        except Exception:
            return t, None

    out = {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        for t, v in ex.map(one, tickers):
            if v and v["mcap"] and v["shares"]:
                out[t] = v
    cache.write_text(json.dumps(out))
    return out


def fetch_ohlcv(tickers):
    """High/Low/Close/Volume for the money-flow + dollar-volume metrics. Cached;
    refetched only when the closes parquet has a newer last date, so it stays in
    step with the daily refresh instead of re-downloading on every build."""
    cache = HERE / "ohlcv.parquet"
    closes_last = pd.read_parquet(DATA / "sp500_closes.parquet").index.max()
    if cache.exists():
        cached = pd.read_parquet(cache)
        have = set(cached["Close"].columns) if "Close" in cached.columns.get_level_values(0) else set()
        if ("Open" in cached.columns.get_level_values(0) and cached.index.max() >= closes_last
                and "SPY" in have):
            return cached
    print("fetching OHLCV for volume + money flow + open (~1-2 min)...", flush=True)
    raw = yf.download(tickers, start=START, auto_adjust=True, progress=False, threads=True)
    df = pd.concat({f: raw[f] for f in ("Open", "High", "Low", "Close", "Volume")}, axis=1)
    df.to_parquet(cache)
    return df


def compute_mfm(ohlcv, tickers):
    """Money Flow Multiplier per day -> DataFrame (dates x tickers).
    MFM = ((C-L)-(H-C))/(H-L), in [-1, +1] — where the close landed in the day's
    range. It's the building block of Accumulation/Distribution; the app reads MFM
    + volume to compute, over the chosen window: CMF = sum(MFM*vol)/sum(vol), and
    dollar net-flow = sum(MFM*vol*close). Shipping MFM (not a fixed-window CMF)
    lets both follow the UI window control."""
    H, L, C = (ohlcv[f][tickers] for f in ("High", "Low", "Close"))
    rng = (H - L).where(lambda x: x != 0)
    return ((C - L) - (H - C)) / rng


def main():
    px = load_prices()
    meta = load_meta()
    print(f"prices: {px.shape[1]} tickers x {px.shape[0]} days from {START}")
    print("fetching shares/market-cap (one-time, cached)...", flush=True)
    fund = fetch_fundamentals(list(px.columns))
    print(f"  got fundamentals for {len(fund)} tickers")

    keep = [t for t in px.columns if t in fund and t in meta.index]
    ohlcv = fetch_ohlcv(keep + ["SPY"])      # +SPY so we have its OPEN (open-to-open, like the strategies)
    keep = [t for t in keep if t in ohlcv["Close"].columns]   # only names we got OHLCV for
    px = px[keep]
    mfm = compute_mfm(ohlcv, keep).reindex(px.index)
    vol_m = ohlcv["Volume"][keep].reindex(px.index) / 1e6     # daily volume, millions of shares
    op = ohlcv["Open"][keep].reindex(px.index)                # daily open, for next-day-open execution
    print(f"  volume + money-flow multiplier computed for {len(keep)} tickers")

    def rnd(v, n):
        return None if pd.isna(v) else round(float(v), n)

    dates = [d.strftime("%Y-%m-%d") for d in px.index]
    stocks = []
    for t in keep:
        stocks.append({
            "t": t,
            "name": str(meta.at[t, "Security"]),
            "sector": str(meta.at[t, "GICS Sector"]),
            "shares": fund[t]["shares"],
            "mcap": fund[t]["mcap"],
            "px": [rnd(v, 3) for v in px[t].values],
            "o": [rnd(v, 3) for v in op[t].values],          # daily open (next-day-open execution)
            "vol": [rnd(v, 2) for v in vol_m[t].values],     # daily volume (millions of shares)
            "mfm": [rnd(v, 3) for v in mfm[t].values],       # daily money-flow multiplier (-1..1)
        })

    drawdowns = drawdown_episodes(load_spy())
    print(f"  {len(drawdowns)} drawdown episodes (>=10%) for the timeline")
    spy_c = ohlcv["Close"]["SPY"].reindex(px.index)       # SPY close + open for the buy & hold benchmark
    spy_o = ohlcv["Open"]["SPY"].reindex(px.index)        # open -> open-to-open, time-aligned with strategies
    out = {"granularity": GRANULARITY, "dates": dates, "stocks": stocks, "drawdowns": drawdowns,
           "spy": [rnd(v, 3) for v in spy_c.values], "spyO": [rnd(v, 3) for v in spy_o.values]}
    # Emit as a JS global (not .json) so index.html loads it via <script> —
    # browsers block fetch() of local file:// json, but script tags work.
    path = HERE / "data.js"
    path.write_text("window.MARKET_DATA = " + json.dumps(out) + ";")
    print(f"wrote {len(stocks)} stocks x {len(dates)} dates -> {path.name} "
          f"({path.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
