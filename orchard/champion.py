"""Champion strategy v5 "quiet strength" — production decision layer.

Pure function of price history -> target weights. No I/O, no clock, no state.
Validated lineage: research/LINEAGE.md (12-1 momentum / realized vol, top 5
equal weight, all-cash when the EW market is below its 200-day MA).
"""

import numpy as np
import pandas as pd

TOP_N = 5
GATE_MA_DAYS = 200
CASH = "BIL"


def decide(closes: pd.DataFrame, universe: list[str], top_n: int,
           cash: str = CASH) -> dict[str, float]:
    """Core v5 'quiet strength' decision. Pure: no I/O, no clock.

    closes: lookahead-safe daily closes incl. universe (+ cash) columns.
    universe: tickers eligible THIS rebalance (caller restricts to those with
              enough history and, for stocks, current membership).
    Returns target weights summing to 1.0; unfilled goes to cash.
    """
    px = closes[universe]
    # Regime gate on an equal-weight RETURN index (rebase each name to its
    # first value, then average) — NOT a mean of price levels, which would let
    # high-priced names dominate the proxy (Block-0 R5 fix).
    rebased = px / px.apply(lambda c: c[c.first_valid_index()])
    mkt = rebased.mean(axis=1)
    if mkt.iloc[-1] < mkt.rolling(GATE_MA_DAYS).mean().iloc[-1]:
        return {cash: 1.0}  # risk-off: gate failed, everything to T-bills

    mom = px.iloc[-22] / px.iloc[-253] - 1
    vol = px.iloc[-253:].pct_change().std() * np.sqrt(252)
    score = (mom / vol).replace([np.inf, -np.inf], np.nan).dropna().sort_values(ascending=False)
    picks = list(score.index[:top_n])
    w = 1.0 / top_n
    weights = {t: w for t in picks}
    weights[cash] = 1.0 - sum(weights.values())
    return weights


def decide_v5(closes: pd.DataFrame, universe: list[str]) -> dict[str, float]:
    """Conservative ETF champion: top 5 equal weight."""
    return decide(closes, universe, TOP_N)


def signal_table(closes: pd.DataFrame, universe: list[str]) -> pd.DataFrame:
    """Diagnostics for the brief: rank, score, momentum, vol, gate state."""
    px = closes[universe]
    mom = px.iloc[-22] / px.iloc[-253] - 1
    vol = px.iloc[-253:].pct_change().std() * np.sqrt(252)
    score = (mom / vol).dropna().sort_values(ascending=False)
    mkt = px.mean(axis=1)
    ma = mkt.rolling(GATE_MA_DAYS).mean()
    out = pd.DataFrame({"score": score, "mom_12_1": mom[score.index],
                        "vol": vol[score.index]})
    out.attrs["gate_on"] = bool(mkt.iloc[-1] >= ma.iloc[-1])
    out.attrs["gate_margin"] = float(mkt.iloc[-1] / ma.iloc[-1] - 1)
    return out
