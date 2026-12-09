"""A PROXY for sectors while the data has no sector tags (advisor build plan B2): groups of stocks whose daily returns moved together over the last year.

Method (docs/advisor/advisor-scorecard.md):
* Input: each scored stock's clean daily returns over its last 250 return days up to as_of (from the scorecard; bonus / split days handled as
  there). Nothing dated after as_of is accepted (checked).
* Pairwise Pearson correlation on the days both stocks have a return; a pair with fewer than ADVISOR_CLUSTER_MIN_OVERLAP common days, or with a
  constant series, counts as correlation 0 (unknown is not "similar").
* Average-linkage agglomerative clustering: start with one group per stock; repeatedly merge the two groups with the highest AVERAGE pairwise
  correlation, while that average is >= ADVISOR_CLUSTER_MIN_CORR (0.5, team to confirm). Ties are broken by the groups' first ticker
  (alphabetical), so the result is fully deterministic: no random start, so no seed is needed.
* Labels P1, P2 ... by group size (largest first), then by first ticker. A label is a correlation group, NOT a sector, and every text says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Mapping

import numpy as np
import pandas as pd

PROXY_NOTE = "proxy: a correlation group from 1-year daily returns, not a sector"


@dataclass(frozen=True)
class SectorProxy:
    as_of: date
    min_corr: float
    min_overlap: int
    groups: dict[str, str]                      # ticker -> label (P1 ...)
    members: dict[str, tuple[str, ...]]         # label -> tickers
    note: str = PROXY_NOTE

    def label_of(self, ticker: str) -> str:
        g = self.groups.get(ticker.strip().upper())
        return f"{g} ({self.note})" if g else f"none ({self.note}; the stock is not scored)"


def correlation_matrix(returns: Mapping[str, pd.Series], as_of: date, min_overlap: int) -> tuple[list[str], np.ndarray]:
    tickers = sorted(returns)
    for t in tickers:
        s = returns[t]
        if len(s) and max(s.index) > as_of:
            raise AssertionError(f"look-ahead: {t}'s returns for the sector proxy at {as_of} hold {max(s.index)}")
    if not tickers:
        return [], np.zeros((0, 0))
    df = pd.DataFrame({t: returns[t] for t in tickers}).sort_index()
    c = df.corr(min_periods=min_overlap).reindex(index=tickers, columns=tickers).to_numpy(dtype=float)
    c = np.nan_to_num(c, nan=0.0)
    np.fill_diagonal(c, 1.0)
    return tickers, c


def correlation_groups(returns: Mapping[str, pd.Series], as_of: date, min_corr: float, min_overlap: int) -> SectorProxy:
    tickers, c = correlation_matrix(returns, as_of, min_overlap)
    n = len(tickers)
    members: list[list[str]] = [[t] for t in tickers]
    sums = c.copy()                              # sums[a, b] = sum of pairwise correlations between groups a and b
    sizes = np.ones(n)
    active = np.ones(n, dtype=bool)
    while active.sum() > 1:
        avg = sums / np.outer(sizes, sizes)
        mask = np.outer(active, active)
        np.fill_diagonal(mask, False)
        avg = np.where(mask, avg, -np.inf)
        best = avg.max()
        if not np.isfinite(best) or best < min_corr:
            break
        # first (a, b) in row-major order with the best value: groups keep the index of their first (alphabetical) ticker, so ties are stable
        a, b = (int(x) for x in np.argwhere(avg == best)[0])
        a, b = min(a, b), max(a, b)
        sums[a, :] += sums[b, :]
        sums[:, a] += sums[:, b]
        sizes[a] += sizes[b]
        active[b] = False
        members[a] = sorted(members[a] + members[b])
        members[b] = []
    groups_list = sorted((m for m in members if m), key=lambda m: (-len(m), m[0]))
    labels = {f"P{k}": tuple(m) for k, m in enumerate(groups_list, start=1)}
    by_ticker = {t: lab for lab, ms in labels.items() for t in ms}
    return SectorProxy(as_of, min_corr, min_overlap, by_ticker, labels)
