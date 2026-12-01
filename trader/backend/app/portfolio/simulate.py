"""Portfolio simulation: a block bootstrap of the joint historical daily returns of the proposed positions (D38).

    returns   joint daily close-to-close returns of the positions, last HISTORY_LOOKBACK_DAYS rows up to as_of, days with a suspected bonus / split break
              in any of them dropped for all (market.AsOfView.daily_returns); tickers sorted, so the column order never depends on input order
    a draw    blocks of SIM_BLOCK_DAYS consecutive rows, each starting at a uniformly drawn row (numpy default_rng(SIM_SEED)), joined until the horizon is
              covered. With a block at least as long as the horizon (the default: 5 >= 1, 2, 5) a draw is ONE historical stretch of h days: the simulation
              re-samples historical windows, it does not create new ones. The output therefore states the number of distinct windows and of
              non-overlapping ones; that, not SIM_DRAWS, is the real sample size.
    P&L       each position held to the end of the horizon (stops and targets are NOT applied inside the simulation; the per-pick touch rates show them),
              minus the fees of today's trades and the selling fees of the new buys at the end of the horizon.
    return    P&L / equity before the trades (cash + holdings at the last close; idle cash earns nothing).
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class SimResult:
    n_draws: int
    n_rows: int
    n_distinct_windows: int
    n_non_overlapping: int
    first_date: str | None
    last_date: str | None
    block_days: int
    seed: int
    mean_pct: float
    median_pct: float
    p10_pct: float
    p90_pct: float
    share_loss: float
    p5_pnl_pkr: float
    share_reach_target: float
    share_days_over_daily_limit: float
    worst_day_pct_of_capital: float


def draw_paths(n_rows: int, h: int, block: int, draws: int, seed: int) -> np.ndarray:
    """Row indexes, shape (draws, h)."""
    if n_rows < max(block, h):
        raise ValueError(f"{n_rows} rows of joint history are fewer than the block ({block}) or the horizon ({h})")
    rng = np.random.default_rng(seed)
    n_blocks = -(-h // block)
    starts = rng.integers(0, n_rows - block + 1, size=(draws, n_blocks))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(draws, n_blocks * block)
    return idx[:, :h]


def simulate(returns: pd.DataFrame, values: dict[str, float], equity: float, capital: float, h: int, *, draws: int, block: int, seed: int,
             fees_now_pkr: float, exit_fee_pct: dict[str, float], target_pct: float, max_loss_per_day_pct: float) -> SimResult | None:
    """`values`: PKR value of each position after today's trades (at the reference prices). None when there is nothing to simulate."""
    tickers = sorted(t for t, v in values.items() if v > 0)
    if not tickers or returns.empty or equity <= 0:
        return None
    r = returns[tickers].to_numpy(dtype=float)
    n = len(r)
    idx = draw_paths(n, h, block, draws, seed)
    v0 = np.array([values[t] for t in tickers])
    paths = r[idx]                                           # (draws, h, k)
    growth = np.cumprod(1 + paths, axis=1)                   # value multiple after each day
    end_values = growth[:, -1, :] * v0
    exit_fees = (end_values * np.array([exit_fee_pct.get(t, 0.0) for t in tickers]) / 100).sum(axis=1)
    pnl = (end_values - v0).sum(axis=1) - fees_now_pkr - exit_fees
    ret = pnl / equity * 100
    before = np.concatenate([np.ones((draws, 1, len(tickers))), growth[:, :-1, :]], axis=1) * v0
    day_pnl = (before * paths).sum(axis=2)                   # (draws, h)
    limit = max_loss_per_day_pct / 100 * capital
    worst_day = day_pnl.min(axis=1)
    dates = list(returns.index)
    return SimResult(draws, n, n - block + 1, n // h, str(dates[0]) if dates else None, str(dates[-1]) if dates else None, block, seed,
                     float(ret.mean()), float(np.median(ret)), float(np.percentile(ret, 10)), float(np.percentile(ret, 90)), float((ret < 0).mean()),
                     float(np.percentile(pnl, 5)), float((ret >= target_pct).mean()), float((worst_day < -limit).mean()) if limit > 0 else 0.0,
                     float(worst_day.min() / capital * 100) if capital > 0 else 0.0)


def correlations(returns: pd.DataFrame) -> pd.DataFrame:
    return returns.corr() if not returns.empty else pd.DataFrame()
