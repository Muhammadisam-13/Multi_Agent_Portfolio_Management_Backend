"""One path-walker for stops and targets, and the historical statistics built with it (D38).

`walk` is used by THREE callers so their numbers can be compared: the historical touch statistics of a suggestion, the paper portfolio's fills and
exits, and the outcome tracker. Its rules (daily data only: the order of the high and the low inside a day is unknown):
  * entry at the OPEN of the first bar (the next trading day after the decision);
  * every bar, first the open: at or below the stop -> out at the open ("stop_at_open", a gap can make the loss larger than planned); at or above the
    target -> out at the open ("target_at_open");
  * then the range: low <= stop and high >= target on the same day -> the STOP is assumed first (conservative); else low <= stop -> out at the stop;
    high >= target -> out at the target;
  * after the last bar, out at its close ("horizon") when `exit_at_end`, else the position is still open.

`baserate_distribution` reproduces the BASERATE item (close-to-close h-day returns of the last 250 trading days, windows crossing a break left out), so a
suggestion can cite that item's id for its distribution. `path_stats` walks every historical entry of the same window: enter at the next open, stop =
k x ATR(14) of that day (capped at one day's price limit), target = the user's target plus round-trip fees; it counts which came first.
Everything takes a frame that is already cut at as_of: no row after it can enter.
"""

from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from app.data.quant.baserate import window_returns
from app.portfolio.market import Bar

EXIT_REASONS = ("stop_at_open", "stop", "target_at_open", "target", "horizon", "open")


@dataclass(frozen=True)
class PathResult:
    entry_date: date
    entry_price: float
    exit_date: date | None
    exit_price: float | None
    exit_reason: str                  # one of EXIT_REASONS ("open": still held after the last bar)
    bars_held: int
    max_adverse_pct: float            # lowest low while held vs the entry, in % (<= 0 unless every low was above the entry)
    max_favourable_pct: float

    @property
    def gross_return_pct(self) -> float | None:
        return None if self.exit_price is None else (self.exit_price / self.entry_price - 1) * 100

    @property
    def stopped(self) -> bool:
        return self.exit_reason in ("stop", "stop_at_open")

    @property
    def reached_target(self) -> bool:
        return self.exit_reason in ("target", "target_at_open")


def walk(bars: list[Bar], stop: float | None, target: float | None, exit_at_end: bool = True, entry_price: float | None = None,
         first_is_entry: bool = True) -> PathResult:
    """Walk `bars`. With `first_is_entry` (default) the first bar is the entry day and the position is bought at `entry_price` (default: that bar's
    open); without it the position was entered earlier at `entry_price` and every bar's own open is checked (the paper portfolio continuing a position)."""
    if not bars:
        raise ValueError("walk needs at least the entry bar")
    entry = bars[0].open if entry_price is None else entry_price
    lo_seen, hi_seen = entry, entry
    for k, b in enumerate(bars):
        o = entry if (k == 0 and first_is_entry) else b.open
        if stop is not None and o <= stop:
            lo_seen = min(lo_seen, o)
            return PathResult(bars[0].date, entry, b.date, o, "stop_at_open", k + 1, (lo_seen / entry - 1) * 100, (hi_seen / entry - 1) * 100)
        if target is not None and o >= target:
            hi_seen = max(hi_seen, o)
            return PathResult(bars[0].date, entry, b.date, o, "target_at_open", k + 1, (lo_seen / entry - 1) * 100, (hi_seen / entry - 1) * 100)
        lo_seen, hi_seen = min(lo_seen, b.low), max(hi_seen, b.high)
        hit_stop = stop is not None and b.low <= stop
        hit_target = target is not None and b.high >= target
        if hit_stop:                                    # also when the target was touched the same day: stop first
            return PathResult(bars[0].date, entry, b.date, stop, "stop", k + 1, (min(lo_seen, stop) / entry - 1) * 100, (hi_seen / entry - 1) * 100)
        if hit_target:
            return PathResult(bars[0].date, entry, b.date, target, "target", k + 1, (lo_seen / entry - 1) * 100, (hi_seen / entry - 1) * 100)
    last = bars[-1]
    if exit_at_end:
        return PathResult(bars[0].date, entry, last.date, last.close, "horizon", len(bars), (lo_seen / entry - 1) * 100, (hi_seen / entry - 1) * 100)
    return PathResult(bars[0].date, entry, None, None, "open", len(bars), (lo_seen / entry - 1) * 100, (hi_seen / entry - 1) * 100)


def bars_of(df: pd.DataFrame) -> list[Bar]:
    return [Bar(r.date, float(r.open), float(r.high), float(r.low), float(r.close)) for r in df[["date", "open", "high", "low", "close"]].itertuples(index=False)]


@dataclass
class Distribution:
    """Close-to-close h-day returns of the last `lookback` rows (the BASERATE definition)."""

    n_windows: int
    n_left_out: int
    first_date: date | None
    last_date: date | None
    p10_pct: float | None
    p50_pct: float | None
    p90_pct: float | None
    mean_pct: float | None
    std_pct: float | None
    share_up: float | None


def baserate_distribution(df: pd.DataFrame, break_rows: list[int], h: int, lookback: int) -> Distribution:
    close = df["close"].to_numpy(dtype=float)
    dates = list(df["date"])
    i = len(close) - 1
    lo = max(0, i - lookback + 1)
    if i - h < lo:
        return Distribution(0, 0, None, None, None, None, None, None, None, None)
    block = window_returns(close, break_rows, h)[lo:i - h + 1]
    usable = block[~np.isnan(block)]
    if not len(usable):
        return Distribution(0, int(len(block)), dates[lo], dates[i], None, None, None, None, None, None)
    p10, p50, p90 = (float(x) for x in np.percentile(usable, [10, 50, 90]))
    std = float(np.std(usable, ddof=1)) if len(usable) > 1 else 0.0
    return Distribution(int(len(usable)), int(len(block) - len(usable)), dates[lo], dates[i], p10, p50, p90, float(usable.mean()), std,
                        float((usable > 0).mean()))


@dataclass
class PathStats:
    n_paths: int
    first_entry: date | None
    last_exit: date | None
    share_target_first: float | None
    share_stop_first: float | None
    share_neither: float | None
    mean_net_return_pct: float | None
    median_net_return_pct: float | None
    p10_net_return_pct: float | None
    p90_net_return_pct: float | None
    mean_adverse_excursion_pct: float | None
    worst_adverse_excursion_pct: float | None
    n_skipped: int = 0
    skipped_reasons: dict = field(default_factory=dict)


def stop_distance_pct(atr_pct: float, k: float, limit_pct: float) -> float:
    """k x ATR(14) in % of the price, never beyond one day's price limit (a stop further away than the lower limit is out of the next day's reach)."""
    return min(k * atr_pct, limit_pct)


def path_stats(df: pd.DataFrame, atr_pct: pd.Series, break_rows: list[int], h: int, lookback: int, k: float, limit_pct: float,
               target_gross_pct: float, round_trip_fee_pct: float) -> PathStats:
    """Every historical entry of the window: decided at the close of row j (lo <= j, j + h <= the last row), entered at the open of j + 1, walked for h bars.
    `atr_pct` is aligned with `df` rows (the ATR in % of the close, known at j). A path whose bars cross a break, or with no ATR at j, is skipped."""
    rows = df.reset_index(drop=True)
    bars = bars_of(rows)
    atr = np.asarray(atr_pct, dtype=float)
    i = len(rows) - 1
    lo = max(0, i - lookback + 1)
    nets, adverse, outcomes = [], [], {"target": 0, "stop": 0, "neither": 0}
    skipped = {"break": 0, "no_atr": 0}
    first_entry = last_exit = None
    for j in range(lo, i - h + 1):
        if any(j < e <= j + h for e in break_rows):
            skipped["break"] += 1
            continue
        if np.isnan(atr[j]):
            skipped["no_atr"] += 1
            continue
        path = bars[j + 1:j + h + 1]
        entry = path[0].open
        dist = stop_distance_pct(atr[j], k, limit_pct)
        res = walk(path, entry * (1 - dist / 100), entry * (1 + target_gross_pct / 100))
        nets.append(res.gross_return_pct - round_trip_fee_pct)
        adverse.append(res.max_adverse_pct)
        outcomes["target" if res.reached_target else "stop" if res.stopped else "neither"] += 1
        first_entry = first_entry or res.entry_date
        last_exit = res.exit_date
    n = len(nets)
    if not n:
        return PathStats(0, None, None, None, None, None, None, None, None, None, None, None, sum(skipped.values()), skipped)
    a = np.array(nets)
    return PathStats(n, first_entry, last_exit, outcomes["target"] / n, outcomes["stop"] / n, outcomes["neither"] / n, float(a.mean()),
                     float(np.median(a)), float(np.percentile(a, 10)), float(np.percentile(a, 90)), float(np.mean(adverse)), float(np.min(adverse)),
                     sum(skipped.values()), skipped)
