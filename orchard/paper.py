"""Paper portfolio: state file + journal, atomic writes, no broker.

State (data/state/paper_v5.json): cash, positions {ticker: shares},
last_rebalance month. Journal (data/state/journal_v5.jsonl): one line per
event — flight-recorder discipline: every decision recorded with its inputs.
"""

import json
import os
from datetime import datetime
from pathlib import Path

STATE_DIR = Path(__file__).resolve().parent.parent / "data" / "state"

COST_RATE = 0.001  # 10 bps per traded dollar, same as backtests


def state_path(book: str) -> Path:
    return STATE_DIR / f"paper_{book}.json"


def journal_path(book: str) -> Path:
    return STATE_DIR / f"journal_{book}.jsonl"


def load_state(book: str):
    p = state_path(book)
    if p.exists():
        return json.loads(p.read_text())
    return None


def save_state(book: str, state):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = state_path(book).with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    os.replace(tmp, state_path(book))  # atomic


def journal(book: str, event: dict):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    event = {"ts": datetime.now().isoformat(timespec="seconds"), **event}
    with open(journal_path(book), "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


def mark_to_market(state, prices) -> float:
    return state["cash"] + sum(
        n * prices[t] for t, n in state["positions"].items()
    )


def rebalance(book: str, state, weights: dict, prices, asof: str):
    """Diff current book against target weights; 'execute' at given prices."""
    value = mark_to_market(state, prices)
    target_shares = {t: value * w / prices[t] for t, w in weights.items() if w > 0}
    traded = 0.0
    for t in set(state["positions"]) | set(target_shares):
        delta = target_shares.get(t, 0.0) - state["positions"].get(t, 0.0)
        traded += abs(delta) * prices[t]
    cost = traded * COST_RATE
    value -= cost
    scale = value / sum(n * prices[t] for t, n in target_shares.items())
    new_positions = {t: n * scale for t, n in target_shares.items()}
    journal(book, {"event": "rebalance", "asof": asof, "weights": weights,
                   "old": state["positions"], "new": new_positions,
                   "traded_notional": round(traded, 2), "cost": round(cost, 4),
                   "value_after": round(value, 2)})
    state["positions"] = new_positions
    state["cash"] = 0.0
    state["last_rebalance"] = asof
    return state
