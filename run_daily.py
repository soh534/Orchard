"""Daily paper-portfolio heartbeat for champion v5.

Run any time (idempotent): refreshes prices, marks the book to market,
rebalances if a new month-end has passed, journals everything, and writes a
plain-words brief to data/state/brief_latest.md (also printed).

First run: initializes a $10,000 paper book at the latest close.
"""

import sys
from datetime import datetime

import pandas as pd

from orchard import paper
from orchard.champion import CASH, decide_v5, signal_table
from orchard.data import UNIVERSE, PriceStore, fetch

START_VALUE = 10_000.0

if "--no-fetch" not in sys.argv:
    print("refreshing prices...", flush=True)
    fetch()

store = PriceStore()
closes = store.closes.dropna(how="all")
asof = closes.index[-1]
prices = closes.loc[asof]
month_ends = store.month_ends()

state = paper.load_state()
lines = [f"# Orchard paper brief — data through {asof:%Y-%m-%d}",
         f"_generated {datetime.now():%Y-%m-%d %H:%M} local_", ""]

if state is None:
    weights = decide_v5(closes, UNIVERSE)
    state = {"cash": START_VALUE, "positions": {}, "last_rebalance": None}
    state = paper.rebalance(state, weights, prices, f"{asof:%Y-%m-%d}")
    lines.append(f"**Initialized** paper book with ${START_VALUE:,.0f}.")
else:
    last_rb = pd.Timestamp(state["last_rebalance"])
    due = [d for d in month_ends if d > last_rb and d <= asof]
    if due:
        weights = decide_v5(store.window(due[-1]), UNIVERSE)
        state = paper.rebalance(state, weights, closes.loc[due[-1]], f"{due[-1]:%Y-%m-%d}")
        lines.append(f"**Rebalanced** on schedule for month-end {due[-1]:%Y-%m-%d}.")

value = paper.mark_to_market(state, prices)
paper.journal({"event": "mark", "asof": f"{asof:%Y-%m-%d}", "value": round(value, 2)})
paper.save_state(state)

sig = signal_table(closes, UNIVERSE)
gate = "ON (invested)" if sig.attrs["gate_on"] else "OFF (cash)"
lines += [f"**Book value:** ${value:,.2f}", "",
          f"**Regime gate:** {gate} — market is {sig.attrs['gate_margin']:+.1%} vs its 200-day average.", "",
          "**Holdings:**"]
for t, n in sorted(state["positions"].items(), key=lambda kv: -kv[1] * prices.get(kv[0], 0)):
    v = n * prices[t]
    label = "T-bills (parked cash)" if t == CASH else t
    lines.append(f"- {label}: ${v:,.2f} ({v / value:.0%})")

lines += ["", "**Signal board (top 8 by quiet strength):**",
          "", "| rank | ticker | score | 12-1 return | volatility |", "|---|---|---|---|---|"]
for i, (t, row) in enumerate(sig.head(8).iterrows(), 1):
    held = " ←held" if t in state["positions"] else ""
    lines.append(f"| {i} | {t}{held} | {row.score:.2f} | {row.mom_12_1:+.0%} | {row.vol:.0%} |")

nxt = [d for d in month_ends if d > asof]
nxt_str = f"{nxt[0]:%Y-%m-%d}" if nxt else "next month-end"
lines += ["", f"**Next scheduled decision:** {nxt_str}. Between now and then the system deliberately does nothing."]

brief = "\n".join(lines)
paper.STATE_DIR.mkdir(parents=True, exist_ok=True)
(paper.STATE_DIR / "brief_latest.md").write_text(brief, encoding="utf-8")
print()
print(brief)
