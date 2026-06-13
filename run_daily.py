"""Daily paper-portfolio heartbeat — runs every book in orchard/books.py.

Idempotent: refreshes prices, marks each book to market, rebalances any book
whose next month-end has passed, journals everything, writes a combined
plain-words brief to data/state/brief_latest.md (also printed).
"""

import sys
from datetime import datetime

import pandas as pd

from orchard import books, paper
from orchard.champion import CASH, GATE_MA_DAYS, decide
from orchard.data import fetch

START_VALUE = 10_000.0


def month_ends(index):
    return pd.DatetimeIndex(index.to_series().groupby(index.to_period("M")).max())


def run_book(book, lines):
    closes = book["closes"]
    name, top_n = book["name"], book["top_n"]
    asof = closes.index[-1]
    prices = closes.loc[asof]
    mes = month_ends(closes.index)

    state = paper.load_state(name)
    if state is None:
        uni = book["universe"](asof)
        weights = decide(closes.loc[:asof], uni, top_n)
        state = {"cash": START_VALUE, "positions": {}, "last_rebalance": None}
        state = paper.rebalance(name, state, weights, prices, f"{asof:%Y-%m-%d}")
        status = f"initialized ${START_VALUE:,.0f}"
    else:
        last_rb = pd.Timestamp(state["last_rebalance"])
        due = [d for d in mes if d > last_rb and d <= asof]
        if due:
            uni = book["universe"](due[-1])
            weights = decide(closes.loc[:due[-1]], uni, top_n)
            state = paper.rebalance(name, state, weights, closes.loc[due[-1]], f"{due[-1]:%Y-%m-%d}")
            status = f"rebalanced for {due[-1]:%Y-%m-%d}"
        else:
            status = "no trade (between month-ends)"

    value = paper.mark_to_market(state, prices)
    paper.journal(name, {"event": "mark", "asof": f"{asof:%Y-%m-%d}", "value": round(value, 2)})
    paper.save_state(name, state)

    # gate diagnostic (equal-weight return index, matches decide())
    uni = book["universe"](asof)
    sub = closes[uni]
    mkt = (sub / sub.apply(lambda c: c[c.first_valid_index()])).mean(axis=1)
    ma = mkt.rolling(GATE_MA_DAYS).mean()
    gate_on = mkt.iloc[-1] >= ma.iloc[-1]
    margin = mkt.iloc[-1] / ma.iloc[-1] - 1

    lines += [f"## {book['label']}", "",
              f"- **Value:** ${value:,.2f}  ({status})",
              f"- **Gate:** {'ON — invested' if gate_on else 'OFF — all T-bills'} "
              f"({margin:+.1%} vs 200-day average)",
              "- **Holdings:**"]
    held = sorted(state["positions"].items(), key=lambda kv: -kv[1] * prices.get(kv[0], 0))
    for t, n in held:
        v = n * prices[t]
        label = "T-bills (cash)" if t == CASH else t
        lines.append(f"    - {label}: ${v:,.0f} ({v / value:.0%})")
    lines.append("")


if "--no-fetch" not in sys.argv:
    print("refreshing prices...", flush=True)
    fetch()

lines = [f"# Orchard paper brief — {datetime.now():%Y-%m-%d %H:%M} local", ""]
for book in books.all_books():
    run_book(book, lines)

brief = "\n".join(lines)
paper.STATE_DIR.mkdir(parents=True, exist_ok=True)
(paper.STATE_DIR / "brief_latest.md").write_text(brief, encoding="utf-8")
print("\n" + brief)
