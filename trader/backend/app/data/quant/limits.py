"""The PSX daily price limit as a dated schedule: a list of (start date, percent), newest entry wins from its start date.

Only values we can show are configured (see docs/decisions.md D27: the user must confirm them against the PSX rulebook).
A date earlier than the first entry has NO known limit: `at()` then returns the earliest configured value with
`known=False`, so callers can say so in item text. We do not invent older values.
"""

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from typing import Iterable

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class PriceLimitSchedule:
    entries: tuple[tuple[date, float], ...]

    def __init__(self, entries: Iterable[tuple[date, float]]):
        items = tuple(sorted((d, float(p)) for d, p in entries))
        if not items:
            raise ValueError("the price limit schedule needs at least one (start date, percent) entry")
        if any(p <= 0 for _, p in items):
            raise ValueError("every price limit percent must be above 0")
        if len({d for d, _ in items}) != len(items):
            raise ValueError("two price limit entries share a start date")
        object.__setattr__(self, "entries", items)

    @property
    def current(self) -> float:
        return self.entries[-1][1]

    @property
    def first_start(self) -> date:
        return self.entries[0][0]

    def at(self, d: date) -> tuple[float, bool]:
        """(percent, known). Before the first entry: the earliest value and known=False."""
        i = bisect_right([s for s, _ in self.entries], d)
        if i == 0:
            return self.entries[0][1], False
        return self.entries[i - 1][1], True

    def series(self, dates: Iterable[date]) -> pd.Series:
        return pd.Series([self.at(d)[0] for d in dates], dtype=float)

    @classmethod
    def constant(cls, pct: float) -> "PriceLimitSchedule":
        return cls([(date.min, pct)])


def limits_for(dates: pd.Series, limit_pct: float, schedule: PriceLimitSchedule | None) -> np.ndarray:
    """One limit per row: from the schedule if there is one, else the constant `limit_pct`."""
    if schedule is None:
        return np.full(len(dates), float(limit_pct))
    return schedule.series(list(dates)).to_numpy()
