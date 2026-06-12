"""Portfolio simulator: feeds the decision layer month by month, applies costs,
records an auditable journal of every rebalance (flight-recorder discipline).
"""

from dataclasses import dataclass, field

import pandas as pd

from .data import PriceStore
from .strategy import DualMomentumParams, decide


@dataclass
class BacktestResult:
    equity: pd.Series                 # daily portfolio value, starts at 1.0
    journal: list[dict] = field(default_factory=list)  # one entry per rebalance


def run(
    store: PriceStore,
    universe: list[str],
    p: DualMomentumParams = DualMomentumParams(),
    start: str = "2007-06-29",
    cost_per_trade: float = 0.001,  # 10 bps each way: commission + spread
    decide_fn=decide,
) -> BacktestResult:
    closes = store.closes
    rebal_days = [d for d in store.month_ends() if d >= pd.Timestamp(start)]

    value = 1.0
    shares: dict[str, float] = {}
    equity_days, equity_vals, journal = [], [], []

    trading_days = closes.loc[rebal_days[0]:].index
    rebal_set = set(rebal_days)

    for day in trading_days:
        px = closes.loc[day]
        if shares:
            value = sum(n * px[t] for t, n in shares.items())
        equity_days.append(day)
        equity_vals.append(value)

        if day in rebal_set:
            # Decide on this close, on data knowable at this close.
            weights = decide_fn(store.window(day), set(shares), universe, p)
            target_shares = {
                t: value * w / px[t] for t, w in weights.items() if w > 0
            }
            # Costs: charged on traded notional, both sides.
            traded = sum(
                abs(target_shares.get(t, 0.0) - shares.get(t, 0.0)) * px[t]
                for t in set(shares) | set(target_shares)
            )
            cost = traded * cost_per_trade
            value -= cost
            scale = value / sum(n * px[t] for t, n in target_shares.items())
            shares = {t: n * scale for t, n in target_shares.items()}
            journal.append(
                {
                    "date": day,
                    "weights": weights,
                    "turnover": traded / (value + cost),
                    "cost": cost,
                    "value": value,
                }
            )

    return BacktestResult(
        equity=pd.Series(equity_vals, index=pd.DatetimeIndex(equity_days)),
        journal=journal,
    )
