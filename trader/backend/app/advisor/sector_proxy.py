"""A PROXY for sectors while the data has no sector tags (advisor build plan B2, changed in B2c / D46): groups of stocks whose daily returns
moved together over the last year, AFTER removing the market's common move.

Method (docs/advisor/advisor-scorecard.md section 7, docs/advisor/advisor-calibration.md):
* Input: each scored stock's clean daily returns over its last 250 return days up to as_of (from the scorecard; bonus / split days handled as
  there). Nothing dated after as_of is accepted (checked).
* Market move removed (D46): each day, the equal-weight mean of the returns of the stocks given (the scoring universe) that have a return that
  day is subtracted from every stock's return. Without this, in a year when the whole market moved together, raw correlation put 62 of 100
  KSE-100 stocks in one group (B2b). The mean includes the stock itself; it is meant for a broad universe (with a handful of stocks, removing
  the mean distorts the correlations).
* Pairwise Pearson correlation of these residuals on the days both stocks have one; a pair with fewer than ADVISOR_CLUSTER_MIN_OVERLAP common
  days, or with a constant series, counts as correlation 0 (unknown is not "similar").
* Average-linkage agglomerative clustering, as in B2: start with one group per stock; repeatedly merge the two groups with the highest AVERAGE
  pairwise correlation, while that average is >= the threshold (ADVISOR_CLUSTER_MIN_CORR, 0.3 since the D46 follow-up; 0.5 before). Ties are broken by the groups' first ticker
  (alphabetical), so the result is fully deterministic: no random start, so no seed is needed.
* Size cap (D46): no group may hold more than ADVISOR_CLUSTER_MAX_SHARE of the stocks (floor of share x n, at least 1). If one would, the
  threshold is raised in steps of ADVISOR_CLUSTER_CAP_STEP (min_corr + k x step) until none does; the threshold used is recorded in
  `used_corr`. The merge order does not depend on the threshold (it only decides where merging stops), so the sequence is computed once and
  each candidate threshold is a prefix of it: identical to re-running the clustering at that threshold.
* Labels P1, P2 ... by group size (largest first), then by first ticker. A label is a correlation group, NOT a sector, and every text says so.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Mapping

import numpy as np
import pandas as pd

PROXY_NOTE = "proxy: a correlation group from 1-year daily returns with the market's move removed, not a sector"


@dataclass(frozen=True)
class SectorProxy:
    as_of: date
    min_corr: float                             # the configured threshold (ADVISOR_CLUSTER_MIN_CORR)
    used_corr: float                            # the threshold used: min_corr, or higher if the size cap raised it
    min_overlap: int
    max_share: float | None                     # the size cap as a share of the stocks (None: no cap)
    max_size: int | None                        # the cap in stocks: floor(max_share x n), at least 1
    market_removed: bool                        # True: residuals after the universe's equal-weight return
    groups: dict[str, str]                      # ticker -> label (P1 ...)
    members: dict[str, tuple[str, ...]]         # label -> tickers
    note: str = PROXY_NOTE

    @property
    def cap_raised(self) -> bool:
        return self.used_corr > self.min_corr

    def label_of(self, ticker: str) -> str:
        g = self.groups.get(ticker.strip().upper())
        return f"{g} ({self.note})" if g else f"none ({self.note}; the stock is not scored)"


def _check_as_of(returns: Mapping[str, pd.Series], as_of: date) -> None:
    for t, s in returns.items():
        if len(s) and max(s.index) > as_of:
            raise AssertionError(f"look-ahead: {t}'s returns for the sector proxy at {as_of} hold {max(s.index)}")


def market_residuals(returns: Mapping[str, pd.Series]) -> dict[str, pd.Series]:
    """Each stock's return minus the equal-weight mean return that day of the stocks given that have one (missing returns are skipped, not
    zero). A stock's residual keeps only its own dates."""
    tickers = sorted(returns)
    if not tickers:
        return {}
    df = pd.DataFrame({t: returns[t] for t in tickers}).sort_index()
    market = df.mean(axis=1, skipna=True)
    res = df.sub(market, axis=0)
    return {t: res[t].reindex(returns[t].index) for t in tickers}


def correlation_matrix(returns: Mapping[str, pd.Series], as_of: date, min_overlap: int,
                       remove_market: bool = True) -> tuple[list[str], np.ndarray]:
    _check_as_of(returns, as_of)
    tickers = sorted(returns)
    if not tickers:
        return [], np.zeros((0, 0))
    series = market_residuals(returns) if remove_market else {t: returns[t] for t in tickers}
    df = pd.DataFrame({t: series[t] for t in tickers}).sort_index()
    c = df.corr(min_periods=min_overlap).reindex(index=tickers, columns=tickers).to_numpy(dtype=float)
    c = np.nan_to_num(c, nan=0.0)
    np.fill_diagonal(c, 1.0)
    return tickers, c


def merge_sequence(c: np.ndarray, min_corr: float) -> list[tuple[float, int, int]]:
    """Average-linkage merges (average correlation, group a, group b) in the order they happen, while the best average is >= min_corr.
    Groups keep the index of their first (alphabetical) ticker, and the first (a, b) in row-major order wins a tie."""
    n = len(c)
    sums = c.copy()                              # sums[a, b] = sum of pairwise correlations between groups a and b
    sizes = np.ones(n)
    active = np.ones(n, dtype=bool)
    merges = []
    while active.sum() > 1:
        avg = sums / np.outer(sizes, sizes)
        mask = np.outer(active, active)
        np.fill_diagonal(mask, False)
        avg = np.where(mask, avg, -np.inf)
        best = avg.max()
        if not np.isfinite(best) or best < min_corr:
            break
        a, b = (int(x) for x in np.argwhere(avg == best)[0])
        a, b = min(a, b), max(a, b)
        sums[a, :] += sums[b, :]
        sums[:, a] += sums[:, b]
        sizes[a] += sizes[b]
        active[b] = False
        merges.append((float(best), a, b))
    return merges


def _groups_after(tickers: list[str], merges: list[tuple[float, int, int]], k: int) -> list[list[str]]:
    members: list[list[str]] = [[t] for t in tickers]
    for _, a, b in merges[:k]:
        members[a] = sorted(members[a] + members[b])
        members[b] = []
    return [m for m in members if m]


def _prefix_for(merges: list[tuple[float, int, int]], threshold: float) -> int:
    """How many merges clustering at `threshold` performs: it stops at the first merge whose average is below the threshold."""
    for i, (h, _, _) in enumerate(merges):
        if h < threshold:
            return i
    return len(merges)


def correlation_groups(returns: Mapping[str, pd.Series], as_of: date, min_corr: float, min_overlap: int, max_share: float | None = None,
                       step: float = 0.01, remove_market: bool = True) -> SectorProxy:
    """The proxy groups. `max_share` None: no size cap (the scorebook passes ADVISOR_CLUSTER_MAX_SHARE)."""
    if step <= 0:
        raise ValueError("the cap step must be > 0")
    tickers, c = correlation_matrix(returns, as_of, min_overlap, remove_market)
    n = len(tickers)
    merges = merge_sequence(c, min_corr)
    max_size = None if max_share is None else max(1, math.floor(max_share * n + 1e-9))
    largest = [1] * (len(merges) + 1)                 # largest group after the first i merges
    sizes = [1] * n
    for i, (_, a, b) in enumerate(merges, start=1):
        sizes[a] += sizes[b]
        largest[i] = max(largest[i - 1], sizes[a])
    k, used = 0, float(min_corr)
    while True:
        used = round(min_corr + k * step, 10)
        cut = _prefix_for(merges, used)
        if max_size is None or n == 0 or largest[cut] <= max_size:
            break
        k += 1                                       # ends: above the highest merge average no merge happens and every group has 1 stock
    groups_list = sorted(_groups_after(tickers, merges, cut), key=lambda m: (-len(m), m[0]))
    labels = {f"P{k}": tuple(m) for k, m in enumerate(groups_list, start=1)}
    by_ticker = {t: lab for lab, ms in labels.items() for t in ms}
    note = PROXY_NOTE if remove_market else "proxy: a correlation group from 1-year daily returns, not a sector"
    return SectorProxy(as_of, float(min_corr), float(used), min_overlap, max_share, max_size, remove_market, by_ticker, labels, note)
