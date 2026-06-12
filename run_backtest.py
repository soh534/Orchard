"""Run the dual-momentum backtest vs buy-and-hold SPY and print the verdict."""

import sys

import pandas as pd

from orchard import report
from orchard.backtest import run
from orchard.data import UNIVERSE, PriceStore, fetch
from orchard.strategy import DualMomentumParams, decide, decide_capture

if "--fetch" in sys.argv:
    print("fetching history...", flush=True)
    print("wrote", fetch())

store = PriceStore()
print(
    f"history: {store.closes.index[0]:%Y-%m-%d} -> {store.closes.index[-1]:%Y-%m-%d}, "
    f"{len(store.closes.columns)} tickers"
)

strategies = {
    "dual momentum": decide,
    "capture asym": decide_capture,
}
rows = []
for name, fn in strategies.items():
    result = run(store, UNIVERSE, DualMomentumParams(), decide_fn=fn)
    rows.append(report.metrics(result.equity, name))
    slug = name.replace(" ", "_")
    result.equity.to_frame("equity").to_parquet(f"data/equity_{slug}.parquet")
    pd.DataFrame(result.journal).to_json(
        f"data/journal_{slug}.json", orient="records", date_format="iso", indent=1
    )

eq = rows[0]
spy = store.closes["SPY"]
spy = spy.loc[spy.index >= pd.Timestamp("2007-06-29")]
spy = spy / spy.iloc[0]
rows.append(report.metrics(spy, "SPY buy & hold"))

report.print_comparison(rows)
print("\nequity curves and journals -> data/")
