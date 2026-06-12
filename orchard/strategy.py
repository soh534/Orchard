"""Decision layer: pure function of (date, holdings, data window) -> target weights.

No I/O, no side effects, no clock reads. Exercisable from a REPL, validatable
by simulation, and later drivable by live data — without changing a line.
"""

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class DualMomentumParams:
    lookback_months: int = 12   # relative-strength ranking window...
    skip_months: int = 1        # ...excluding the most recent month (12-1 spec)
    gate_months: int = 6        # absolute-momentum gate window
    top_n: int = 5              # slots to fill
    hold_band: int = 8          # keep an incumbent unless it falls below this rank
    benchmark: str = "SPY"
    cash: str = "BIL"


def momentum_return(closes: pd.DataFrame, months: int, skip: int = 0) -> pd.Series:
    """Total return over the trailing `months`, excluding the last `skip` months.

    Uses ~21 trading days per month on the data actually present in the window,
    so it never reaches past the as-of date.
    """
    end = -skip * 21 - 1 if skip > 0 else -1
    start = -(months + skip) * 21 - 1
    if abs(start) > len(closes):
        return pd.Series(dtype=float)
    return closes.iloc[end] / closes.iloc[start] - 1.0


def decide(
    closes: pd.DataFrame,
    holdings: set[str],
    universe: list[str],
    p: DualMomentumParams = DualMomentumParams(),
) -> dict[str, float]:
    """Dual momentum: rank by 12-1 return relative to the benchmark.

    closes: lookahead-safe daily closes (PriceStore.window output).
    holdings: tickers currently held (for the no-trade band).
    """
    rel = momentum_return(closes[universe], p.lookback_months, p.skip_months)
    bench = momentum_return(closes[[p.benchmark]], p.lookback_months, p.skip_months)
    signal = (rel - bench.iloc[0]).dropna()
    return select(signal, closes, holdings, universe, p)


def capture_asymmetry(
    closes: pd.DataFrame, universe: list[str], benchmark: str, months: int = 12
) -> pd.Series:
    """Up-capture minus down-capture over trailing `months` of daily returns.

    Positive: catches more of the benchmark's up days than it suffers of its
    down days — either asymmetric sensitivity or steady private drift.
    """
    cols = list(dict.fromkeys(universe + [benchmark]))
    rets = closes[cols].iloc[-(months * 21 + 1):].pct_change().dropna()
    b = rets[benchmark]
    up_cap = rets.loc[b > 0, universe].mean() / b[b > 0].mean()
    down_cap = rets.loc[b < 0, universe].mean() / b[b < 0].mean()
    return up_cap - down_cap


def decide_capture(
    closes: pd.DataFrame,
    holdings: set[str],
    universe: list[str],
    p: DualMomentumParams = DualMomentumParams(),
) -> dict[str, float]:
    """Asymmetry strategy: rank by capture spread, same gate and band."""
    signal = capture_asymmetry(closes, universe, p.benchmark).dropna()
    return select(signal, closes, holdings, universe, p)


def select(
    signal: pd.Series,
    closes: pd.DataFrame,
    holdings: set[str],
    universe: list[str],
    p: DualMomentumParams,
) -> dict[str, float]:
    """Shared machinery: gate, hold band, slot filling, cash remainder.

    Returns target weights summing to 1.0. Unfilled slots go to cash.
    """
    signal = signal.sort_values(ascending=False)

    # Gate: own 6-month return must beat 6 months of T-bills.
    own = momentum_return(closes[universe], p.gate_months)
    cash_hurdle = momentum_return(closes[[p.cash]], p.gate_months).iloc[0]
    passes_gate = own > cash_hurdle

    ranks = {t: i + 1 for i, t in enumerate(signal.index)}
    picks: list[str] = []
    # Incumbents stay while inside the hold band and passing the gate.
    for t in signal.index:
        if t in holdings and ranks[t] <= p.hold_band and passes_gate.get(t, False):
            picks.append(t)
    # Fill remaining slots from the top of the ranking.
    for t in signal.index:
        if len(picks) >= p.top_n:
            break
        if t not in picks and ranks[t] <= p.top_n and passes_gate.get(t, False):
            picks.append(t)

    w = 1.0 / p.top_n
    weights = {t: w for t in picks[: p.top_n]}
    weights[p.cash] = 1.0 - sum(weights.values())  # gated-out slots park in T-bills
    return weights
