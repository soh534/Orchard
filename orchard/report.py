"""Performance metrics: the handful of numbers that decide if a strategy lives."""

import pandas as pd


def metrics(equity: pd.Series, label: str) -> dict:
    daily = equity.pct_change().dropna()
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    cagr = (equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1
    running_max = equity.cummax()
    drawdown = equity / running_max - 1
    sharpe = daily.mean() / daily.std() * (252**0.5)
    return {
        "label": label,
        "cagr": cagr,
        "max_drawdown": drawdown.min(),
        "dd_date": drawdown.idxmin(),
        "sharpe": sharpe,
        "total_return": equity.iloc[-1] / equity.iloc[0] - 1,
        "worst_year": daily.groupby(daily.index.year).apply(lambda r: (1 + r).prod() - 1).min(),
    }


def print_comparison(rows: list[dict]) -> None:
    header = f"{'':16}{'CAGR':>8}{'MaxDD':>9}{'Sharpe':>8}{'Total':>9}{'WorstYr':>9}"
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r['label']:16}{r['cagr']:8.1%}{r['max_drawdown']:9.1%}"
            f"{r['sharpe']:8.2f}{r['total_return']:9.0%}{r['worst_year']:9.1%}"
        )
