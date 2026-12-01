"""Suspected bonus / split events in unadjusted PSX prices, and what we do about them (decision D27).

PSX prices are as printed, so a bonus issue or split shows up as a one-day drop bigger than the daily price limit. We do
not have a corporate-actions record, so everything here is INFERRED from the prices alone:

  1. A "break" is a close-to-close move beyond the day's price limit plus a tolerance (the limit can change by date).
  2. A downward break is "matched" when one clean ratio f in CLEAN_FACTORS explains it: the residual
     (close * f / previous_close - 1) is within `residual_pct` of zero, and no other ratio also lands inside the day's
     price limit (otherwise the match would be a guess). The earlier prices are then divided by f and earlier volumes
     multiplied by f ("adjusted by inferred factor f"). The real day move is the small residual.
  3. Every other break (upward, no clean ratio, ambiguous) is "unmatched": no adjustment is made, and every indicator
     whose look-back window crosses the break is left out (see indicators.py).

Cash dividends and small bonuses inside the limit are never adjusted (they cannot be told apart from trading).
Causality: an event depends only on rows up to and including its own date, so adding later rows never changes it.
"""

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

CLEAN_FACTORS = (1.25, 1.5, 2.0, 4.0, 5.0, 10.0)


@dataclass(frozen=True)
class CorporateEvent:
    index: int                    # row of the first post-event close
    date: date
    prev_close: float
    close: float
    raw_move_pct: float
    limit_pct: float
    factor: float | None          # None = unmatched
    residual_pct: float | None    # day move left after the factor, in %
    reason: str

    @property
    def matched(self) -> bool:
        return self.factor is not None

    @property
    def label(self) -> str:
        if self.matched:
            return (f"{self.date.isoformat()}: close {self.prev_close:.2f} -> {self.close:.2f} ({self.raw_move_pct:+.2f}% as printed); "
                    f"adjusted by inferred factor {self.factor:g} (residual move {self.residual_pct:+.2f}%)")
        return (f"{self.date.isoformat()}: close {self.prev_close:.2f} -> {self.close:.2f} ({self.raw_move_pct:+.2f}% as printed); "
                f"not adjusted ({self.reason}), windows crossing it are left out of the indicators")


def match_factor(prev_close: float, close: float, limit_pct: float, residual_pct: float,
                 factors: tuple[float, ...] = CLEAN_FACTORS) -> tuple[float | None, float | None, str]:
    """(factor, residual %, reason). factor is None when no clean ratio explains the drop."""
    if close >= prev_close:
        return None, None, "upward jump: not a bonus or split pattern"
    residuals = {f: (close * f / prev_close - 1) * 100 for f in factors}
    best = min(residuals, key=lambda f: abs(residuals[f]))
    if abs(residuals[best]) > residual_pct:
        return None, None, f"ratio {prev_close / close:.3f} is not within {residual_pct:g}% of any clean ratio"
    rivals = [f for f in factors if f != best and abs(residuals[f]) <= limit_pct]
    if rivals:
        return None, None, f"ratio {prev_close / close:.3f} fits factor {best:g} but also {rivals[0]:g} within the price limit: ambiguous"
    return best, residuals[best], "clean ratio"


def find_events(df: pd.DataFrame, limits: np.ndarray, tolerance_pct: float = 1.0, residual_pct: float = 5.0,
                factors: tuple[float, ...] = CLEAN_FACTORS) -> list[CorporateEvent]:
    """Events of a price frame (oldest first, columns date and close); `limits` holds one price limit per row."""
    close = df["close"].to_numpy(dtype=float)
    dates = list(df["date"])
    out = []
    for i in range(1, len(close)):
        move = (close[i] / close[i - 1] - 1) * 100
        if abs(move) > limits[i] + tolerance_pct:
            f, res, why = match_factor(close[i - 1], close[i], float(limits[i]), residual_pct, factors)
            out.append(CorporateEvent(i, dates[i], float(close[i - 1]), float(close[i]), float(move), float(limits[i]), f, res, why))
    return out


def adjust_for_events(df: pd.DataFrame, events: list[CorporateEvent]) -> pd.DataFrame:
    """Copy of `df` with rows before each matched event divided by its factor (volume multiplied). Raw columns are kept
    as `raw_close`. Several events compound."""
    out = df.copy().reset_index(drop=True)
    out["raw_close"] = out["close"].astype(float)
    for e in events:
        if not e.matched:
            continue
        before = out.index < e.index
        for col in ("open", "high", "low", "close"):
            out.loc[before, col] = out.loc[before, col].astype(float) / e.factor
        out.loc[before, "volume"] = out.loc[before, "volume"].astype(float) * e.factor
    return out
