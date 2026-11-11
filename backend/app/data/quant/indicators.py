"""Technical indicators as pure functions on a price DataFrame. No network, no clock, no files.

Input: DataFrame with columns date, open, high, low, close, volume, oldest first, one row per trading day.
Every indicator at row t uses rows <= t only (rolling windows and Wilder recursions that start at row 0), so the value
for a date does not change when later rows are added. tests/test_indicators.py checks that directly.

Definitions (all percentages are plain numbers, 1.5 = 1.5 %):
  ret_1d / ret_5d / ret_20d    close / close n rows ago - 1
  vol_20d                      sample standard deviation (ddof=1) of the last 20 daily returns
  atr_14, atr_14_pct           Wilder ATR: true range = max(H-L, |H-prevC|, |L-prevC|); first value is the mean of the
                               first 14 true ranges (rows 1..14), then ATR = (ATR_prev * 13 + TR) / 14
  rsi_14                       Wilder RSI: first averages are the means of the first 14 gains and losses, then
                               avg = (avg_prev * 13 + x) / 14; RSI = 100 - 100 / (1 + avg_gain / avg_loss)
  sma_20, sma_50               simple moving averages of close; sma_20_gap_pct / sma_50_gap_pct = close / sma - 1
  volume_z_20                  (volume - mean) / std of the PREVIOUS 20 days' volume (today excluded)
  median_value_20              median of close * volume over the last 20 days, in PKR (liquidity)
  dist_52w_high_pct / low_pct  close / highest high (lowest low) of the last 252 rows - 1 (needs a full window)
  gap_pct                      overnight gap: open / previous close - 1
  rel_strength_20d             ret_20d of the stock minus ret_20d of the benchmark, percentage points
  limit_proximity              +1 / -1 when the day's move is within `near_fraction` of the daily price limit up / down
  jump_20d, jump_252d          1 when a suspected bonus/split break (a move beyond the day's price limit) lies in the last 20 / 252 rows

Corporate actions (corporate_actions.py, D27): a break that a clean ratio explains is back-adjusted (earlier prices divided
by the inferred factor, earlier volume multiplied) before anything above is computed; `close` stays the raw printed close and
`atr_14`, `sma_20` and `sma_50` are rescaled to the prices printed on that date. A break that no clean ratio explains is not adjusted, and every
value whose look-back window crosses it is NaN (ATR and RSI use 5 x their length, as their recursion never fully forgets).
The price limit may change by date (limits.py).
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from app.data.quant.corporate_actions import adjust_for_events, find_events
from app.data.quant.limits import PriceLimitSchedule, limits_for

REQUIRED = ["date", "open", "high", "low", "close", "volume"]


@dataclass(frozen=True)
class IndicatorParams:
    atr_n: int = 14
    rsi_n: int = 14
    vol_n: int = 20
    sma_fast: int = 20
    sma_slow: int = 50
    z_n: int = 20
    liquidity_n: int = 20
    year_n: int = 252
    rs_n: int = 20
    limit_pct: float = 10.0
    near_fraction: float = 0.9
    jump_tolerance_pct: float = 1.0
    limit_schedule: PriceLimitSchedule | None = None    # dated limits; limit_pct is used when there is none
    adjust_residual_pct: float = 5.0


def _wilder(x: pd.Series, n: int, first: int) -> pd.Series:
    """Wilder smoothing: the value at row `first + n - 1` is the mean of rows first..first+n-1, then recursive."""
    out = np.full(len(x), np.nan)
    v = x.to_numpy(dtype=float)
    end = first + n - 1
    if len(v) <= end or np.isnan(v[first:end + 1]).any():
        return pd.Series(out, index=x.index)
    out[end] = v[first:end + 1].mean()
    for i in range(end + 1, len(v)):
        out[i] = np.nan if np.isnan(v[i]) else (out[i - 1] * (n - 1) + v[i]) / n
    return pd.Series(out, index=x.index)


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()], axis=1).max(axis=1)
    tr.iloc[0] = np.nan          # no previous close
    return tr


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return _wilder(true_range(df), n, first=1)


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    change = close.diff()
    gain, loss = change.clip(lower=0), (-change).clip(lower=0)
    avg_gain, avg_loss = _wilder(gain, n, first=1), _wilder(loss, n, first=1)
    rs = avg_gain / avg_loss
    out = 100 - 100 / (1 + rs)
    out = out.where(avg_loss != 0, 100.0)                       # no losses at all: RSI 100
    out = out.where(~((avg_loss == 0) & (avg_gain == 0)), 50.0)  # flat: 50
    return out.where(avg_gain.notna() & avg_loss.notna())


def detect_unadjusted_jumps(df: pd.DataFrame, limit_pct, tolerance_pct: float = 1.0) -> pd.Series:
    """True on rows whose close-to-close move is bigger than the daily price limit plus a tolerance.

    PSX cannot move a share by more than its limit in one session, so a bigger move is a bonus, split or similar event
    that the price series does not adjust for, not a real return. Small events (a 5 % bonus, most dividends) stay
    inside the limit and cannot be told apart from trading, so they are not flagged.
    """
    ret = df["close"].pct_change() * 100
    return (ret.abs() > np.asarray(limit_pct, dtype=float) + tolerance_pct).fillna(False)      # limit: one number or one per row


def compute_indicators(df: pd.DataFrame, benchmark_close: pd.Series | None = None,
                       params: IndicatorParams = IndicatorParams()) -> pd.DataFrame:
    """One row per input row, indexed by date, with every indicator. `benchmark_close` is indexed by date."""
    missing = [c for c in REQUIRED if c not in df.columns]
    if missing:
        raise ValueError(f"price frame is missing columns {missing}")
    p = params
    df = df.sort_values("date").reset_index(drop=True)
    limits = limits_for(df["date"], p.limit_pct, p.limit_schedule)
    events = find_events(df, limits, p.jump_tolerance_pct, p.adjust_residual_pct)
    adj = adjust_for_events(df, events)
    raw_close = df["close"].astype(float)
    close, volume = adj["close"].astype(float), adj["volume"].astype(float)
    ret = close.pct_change()
    out = pd.DataFrame({"date": df["date"], "close": raw_close})

    for n in (1, 5, 20):
        out[f"ret_{n}d"] = (close / close.shift(n) - 1) * 100
    out["vol_20d"] = ret.rolling(p.vol_n, min_periods=p.vol_n).std(ddof=1) * 100
    out["atr_14"] = atr(adj, p.atr_n)
    out["atr_14_pct"] = out["atr_14"] / close * 100
    out["rsi_14"] = rsi(close, p.rsi_n)
    for name, n in (("sma_20", p.sma_fast), ("sma_50", p.sma_slow)):
        out[name] = close.rolling(n, min_periods=n).mean()
        out[f"{name}_gap_pct"] = (close / out[name] - 1) * 100
    prev = volume.shift(1).rolling(p.z_n, min_periods=p.z_n)
    out["volume_z_20"] = (volume - prev.mean()) / prev.std(ddof=1)
    out.loc[prev.std(ddof=1) == 0, "volume_z_20"] = np.nan
    out["median_value_20"] = (close * volume).rolling(p.liquidity_n, min_periods=p.liquidity_n).median()
    high52 = adj["high"].astype(float).rolling(p.year_n, min_periods=p.year_n).max()
    low52 = adj["low"].astype(float).rolling(p.year_n, min_periods=p.year_n).min()
    out["dist_52w_high_pct"] = (close / high52 - 1) * 100
    out["dist_52w_low_pct"] = (close / low52 - 1) * 100
    out["gap_pct"] = (adj["open"].astype(float) / close.shift(1) - 1) * 100

    if benchmark_close is not None and len(benchmark_close):
        bench = pd.Series(df["date"].map(benchmark_close.to_dict()).astype(float).to_numpy())
        out["rel_strength_20d"] = ((close / close.shift(p.rs_n)) - (bench / bench.shift(p.rs_n))) * 100
    else:
        out["rel_strength_20d"] = np.nan

    day_move = ret * 100
    near = limits * p.near_fraction
    out["limit_proximity"] = np.where(day_move >= near, 1.0, np.where(day_move <= -near, -1.0, 0.0))
    out.loc[day_move.isna(), "limit_proximity"] = np.nan
    jump = detect_unadjusted_jumps(df, limits, p.jump_tolerance_pct).astype(float)
    out["jump_20d"] = jump.rolling(20, min_periods=1).max()
    out["jump_252d"] = jump.rolling(p.year_n, min_periods=1).max()

    # atr_14 and the moving averages are in PKR: express them in the prices printed on each date (rows before a later adjusted
    # event were divided by its factor)
    later = np.ones(len(df))
    for e in events:
        if e.matched:
            later[:e.index] *= e.factor
    for col in ("atr_14", "sma_20", "sma_50"):
        out[col] = out[col] * later

    # values whose look-back window crosses a break that no clean ratio explains are left out
    for e in events:
        if e.matched:
            continue
        for cols, width in _WINDOWS:
            out.loc[out.index[e.index:e.index + width], list(cols)] = np.nan
    return out.set_index("date")


# columns -> number of rows from the break (inclusive) that are contaminated by it
_WINDOWS = (
    (("ret_1d", "gap_pct", "limit_proximity"), 1),
    (("ret_5d",), 5),
    (("ret_20d", "vol_20d", "sma_20", "sma_20_gap_pct", "rel_strength_20d"), 20),
    (("volume_z_20",), 21),
    (("sma_50", "sma_50_gap_pct"), 50),
    (("atr_14", "atr_14_pct", "rsi_14"), 70),
    (("dist_52w_high_pct", "dist_52w_low_pct"), 252),
)
