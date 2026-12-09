"""Portfolio weights and path risk for the advisor: long-only minimum variance with a per-stock cap, inverse volatility, annual volatility and
worst drawdown of a daily return series.

Moved here unchanged from scripts/advisor_calibration.py (task B2b, where they are tested: tests/test_advisor_calibration.py) so the starter
portfolio (B3a, app/advisor/starter.py) and the calibration script share one implementation. The script imports them from here.
Pure numpy, deterministic, no data access.
"""

from __future__ import annotations

import math

import numpy as np

YEAR = 250                    # trading days in a year (as in the scorecard)


def ann_vol(r: np.ndarray) -> float:
    """Annual volatility in % of daily returns (sample std, ddof 1, x sqrt(250))."""
    return float(np.std(r, ddof=1) * math.sqrt(YEAR) * 100)


def max_drawdown(r: np.ndarray) -> float:
    """Largest fall in % from a running peak of the growth of 1 along the daily returns."""
    idx = np.concatenate([[1.0], np.cumprod(1 + r)])
    return float(np.max(1 - idx / np.maximum.accumulate(idx)) * 100)


def project_capped_simplex(v: np.ndarray, cap: float) -> np.ndarray:
    """Euclidean projection of v onto {w : 0 <= w <= cap, sum w = 1} (exact: the sum is piecewise linear in the shift)."""
    n = len(v)
    if n * cap < 1 - 1e-12:
        raise ValueError(f"a cap of {cap} needs at least {math.ceil(1 / cap)} stocks; got {n}")
    cands = np.sort(np.concatenate([v, v - cap]))
    sums = np.clip(v[None, :] - cands[:, None], 0, cap).sum(axis=1)          # decreasing in the shift
    k = int(np.searchsorted(-sums, -1.0))                                    # first candidate whose sum is <= 1
    if k == 0:
        tau = cands[0]
    elif k >= len(cands):
        tau = cands[-1]
    else:
        t0, t1, s0, s1 = cands[k - 1], cands[k], sums[k - 1], sums[k]
        tau = t0 if s0 == s1 else t0 + (s0 - 1) * (t1 - t0) / (s0 - s1)
    return np.clip(v - tau, 0, cap)


def min_variance(cov: np.ndarray, cap: float, iters: int = 20000, tol: float = 1e-11) -> np.ndarray:
    """Long-only minimum-variance weights with a per-stock cap: accelerated projected gradient (FISTA), deterministic start at equal weights."""
    n = len(cov)
    w = project_capped_simplex(np.full(n, 1.0 / n), cap)
    lip = 2 * float(np.max(np.linalg.eigvalsh(cov)))
    if lip <= 0:
        return w
    step, y, t = 1.0 / lip, w.copy(), 1.0
    for _ in range(iters):
        w_new = project_capped_simplex(y - step * 2 * cov @ y, cap)
        t_new = (1 + math.sqrt(1 + 4 * t * t)) / 2
        y = w_new + (t - 1) / t_new * (w_new - w)
        if np.max(np.abs(w_new - w)) < tol:
            w = w_new
            break
        w, t = w_new, t_new
    return w


def inverse_vol(r: np.ndarray) -> np.ndarray:
    """Weights proportional to 1 / the sample std of each column (columns = stocks), summing to 1."""
    sd = np.array([np.std(c[np.isfinite(c)], ddof=1) for c in r.T])
    inv = np.where(sd > 0, 1 / sd, 0.0)
    return inv / inv.sum()
