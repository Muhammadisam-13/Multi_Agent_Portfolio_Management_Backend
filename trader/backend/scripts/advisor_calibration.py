"""Calibration run of the B2 scorecard on real prices (advisor build plan, task B2b). NOT part of the app; an evaluation script.

What it does, for each as_of given (default 2026-12-08, 2026-10-12, 2026-06-30), on prices read ONCE (one query) and then held in memory:
1. Scorebook of the scoring universe (app/advisor/scorecard.build_scorebook): how many are scored, how many carry each data-quality flag, the
   distribution (min, p10, p50, p90, max) of vol_250, max_drawdown_1y and median_value_20, and the seconds the build took.
2. Goal filters: how many scored stocks pass Stability and Preserve at each risk level with the configured bands, and the share of the universe;
   for every goal x risk level, how many of the 25 debatable stocks are scored and pass.
3. Reference portfolios (daily rebalanced to their weights, clean returns as in the scorecard; a missing day counts as no move):
   (a) equal weight of all scored stocks, (b) equal weight of the 10 most liquid (median_value_20 at as_of), (c) minimum variance of the 25 debatable
   stocks with a 15 % weight cap, (d) inverse volatility of the 25 debatable stocks. For each: annual volatility and worst drawdown over the last 250
   trading days to as_of, and their distribution over rolling 250-day windows (one every 21 trading days) across the available history up to as_of.
   Members are fixed at as_of (today's KSE-100: survivorship); in each window a member needs >= 80 % of the window's days; (c) and (d) are weighted
   from that window's own returns (in-sample: this measures what risk is ACHIEVABLE, it is not a backtest of returns).
4. Sector proxy: number of groups, sizes, members of the 5 largest (a PROXY, not sectors), and stability between the as_of dates (adjusted Rand
   index and the overlap of "same group" pairs on the stocks scored at both dates).
5. Top 10 stocks per goal at the first as_of, by overall fit score, with whether they pass the goal's filter at each level (names only, no claim).
6. Monthly information coefficient of each goal's overall score vs the next month's return (scripts/advisor_ic.py functions), over the
   available history up to the first as_of: months, mean, sd, t, stocks per month. Reported as it comes out; NOTHING is tuned on it.
7. A proposal computed by a fixed rule from the risk distribution only (never from returns): risk bands per level from the reference portfolios'
   rolling-window volatility and drawdown (pooled over the four portfolios: the 5th to 95th percentile is the achievable range, split into thirds:
   conservative the lowest third, moderate the middle, aggressive the top; rounded to 0.5), and, when a current stock filter excludes more than
   half the universe, a percentile rule for it (Stability / Preserve keep the lowest third / half / two thirds of the universe by vol_250 /
   max_drawdown_1y at conservative / moderate / aggressive). The filter counts are also given under the proposed bands.

Task B2c (D46) changed the code it measures: the Stability / Preserve filters are now that percentile rule (ADVISOR_FILTER_KEEP_SHARE), and the
sector proxy clusters residual returns (market move removed) with a size cap. The script now also reports, per as_of: the threshold the proxy
used and whether the cap raised it; the distribution of the pairwise residual correlations; the groups B2's method (raw returns, no cap) would
give, for comparison; groups at a few other thresholds (sensitivity, nothing chosen from it); and, for each filtered goal and level, whether fewer
than FALLBACK_MIN debatable stocks pass (a fallback is then needed; the script only says so).

Prices (one of):
    python scripts/advisor_calibration.py --database [--json out.json]   # evidence.prices through the existing reader settings (backend/.env)
    python scripts/advisor_calibration.py --csv-dir <folder>             # one <TICKER>.csv per stock: date,open,high,low,close,volume
    python scripts/advisor_calibration.py --synthetic 40 --days 900      # seeded synthetic fixture (tests)
--database makes ONE read-only query (Mizan's DbPrices.warm, a SELECT on evidence.prices) for the candidates (data/kse100_names.json at the Mizan
root, plus app/data/universe.json) and writes nothing anywhere except the optional --json file. It prints counts and aggregate statistics only:
never the URL, a credential or any setting value. --no-ic skips step 6 (the slow part).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Callable, Iterable, Mapping

import numpy as np
import pandas as pd

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.advisor.goals import FILTER_METRIC, GOALS, cutoff_value, goal_filter, keep_share  # noqa: E402
from app.advisor.scorecard import ScoreBook, build_scorebook, clean_returns, overall_score  # noqa: E402
from app.advisor.sector_proxy import correlation_groups, correlation_matrix  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.portfolio.risk import LEVELS  # noqa: E402

DEFAULT_AS_OF = (date(2026, 12, 8), date(2026, 10, 12), date(2026, 6, 30))
WINDOW = 250                 # trading days in a window (1 year, as in the scorecard)
STEP = 21                    # rolling windows: one every 21 trading days
MIN_COVERAGE = 0.8           # a member needs a return on at least this share of a window's days
MINVAR_CAP = 0.15
N_LIQUID = 10
FLAG_CODES = ("history_short", "stale_price", "gaps", "halts", "corporate_action_breaks", "no_prices")
DIST_METRICS = ("vol_250", "max_drawdown_1y", "median_value_20")
FILTER_GOALS = ("stability", "preserve")
FALLBACK_MIN = 3             # fewer debatable stocks passing a goal's filter at a level than this: a fallback is needed (B2c)
SENSITIVITY_CORR = (0.3, 0.4, 0.5, 0.6)                                         # proxy thresholds reported for information only
PORTFOLIOS = {"a_equal_all": "equal weight, all scored stocks", "b_equal_liquid10": "equal weight, 10 most liquid (median_value_20 at as_of)",
              "c_minvar_debate25": "minimum variance, 25 debatable stocks, 15 % cap", "d_invvol_debate25": "inverse volatility, 25 debatable stocks"}


# --- small statistics --------------------------------------------------------------------------------------------------------------------
def dist(values: Iterable[float | None]) -> dict:
    """n, min, p10, p50, p90, max of the finite values (numpy linear interpolation); empty -> n 0."""
    v = np.array([x for x in values if x is not None and np.isfinite(x)], dtype=float)
    if not len(v):
        return {"n": 0}
    q = np.quantile(v, [0.1, 0.5, 0.9])
    return {"n": int(len(v)), "min": float(v.min()), "p10": float(q[0]), "p50": float(q[1]), "p90": float(q[2]), "max": float(v.max())}


def ann_vol(r: np.ndarray) -> float:
    return float(np.std(r, ddof=1) * math.sqrt(WINDOW) * 100)


def max_drawdown(r: np.ndarray) -> float:
    idx = np.concatenate([[1.0], np.cumprod(1 + r)])
    return float(np.max(1 - idx / np.maximum.accumulate(idx)) * 100)


def adjusted_rand(a: Mapping[str, str], b: Mapping[str, str]) -> float | None:
    """Adjusted Rand index of two groupings on their common keys (1 = identical, about 0 = chance). None with fewer than 2 common keys."""
    common = sorted(set(a) & set(b))
    n = len(common)
    if n < 2:
        return None

    def c2(x: float) -> float:
        return x * (x - 1) / 2

    s_ij = sum(c2(v) for v in Counter((a[t], b[t]) for t in common).values())
    s_a = sum(c2(v) for v in Counter(a[t] for t in common).values())
    s_b = sum(c2(v) for v in Counter(b[t] for t in common).values())
    expected = s_a * s_b / c2(n)
    top = (s_a + s_b) / 2
    if top == expected:
        return 1.0 if s_ij == expected else 0.0
    return float((s_ij - expected) / (top - expected))


def pair_overlap(a: Mapping[str, str], b: Mapping[str, str]) -> dict:
    """Pairs of common stocks in the same group at a, at b, at both, and both / either (Jaccard)."""
    common = sorted(set(a) & set(b))
    pa = {(x, y) for i, x in enumerate(common) for y in common[i + 1:] if a[x] == a[y]}
    pb = {(x, y) for i, x in enumerate(common) for y in common[i + 1:] if b[x] == b[y]}
    either = len(pa | pb)
    return {"common_stocks": len(common), "pairs_a": len(pa), "pairs_b": len(pb), "pairs_both": len(pa & pb),
            "jaccard": round(len(pa & pb) / either, 4) if either else None}


# --- weights ----------------------------------------------------------------------------------------------------------------------------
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
    sd = np.array([np.std(c[np.isfinite(c)], ddof=1) for c in r.T])
    inv = np.where(sd > 0, 1 / sd, 0.0)
    return inv / inv.sum()


def equal(r: np.ndarray) -> np.ndarray:
    return np.full(r.shape[1], 1.0 / r.shape[1])


WEIGHTERS: dict[str, tuple[Callable[[np.ndarray], np.ndarray], int]] = {
    "equal": (equal, 2),
    "invvol": (inverse_vol, 2),
    "minvar": (lambda r: min_variance(np.cov(r, rowvar=False, ddof=1), MINVAR_CAP), math.ceil(1 / MINVAR_CAP)),
}


# --- returns panel and portfolios ------------------------------------------------------------------------------------------------------
def returns_panel(frames: Mapping[str, pd.DataFrame], tickers: Iterable[str], as_of: date, settings: Settings) -> pd.DataFrame:
    """Clean daily returns (fractions) of the tickers, rows = every date any of them has a return, up to as_of; NaN where a stock has no return
    (no row that day, or a break no ratio explains)."""
    cols = {}
    for t in sorted(set(tickers)):
        f = frames.get(t)
        if f is None:
            continue
        f = f[f["date"] <= as_of].sort_values("date").reset_index(drop=True)
        if len(f) < 2:
            continue
        r, _, _ = clean_returns(f, settings)
        cols[t] = pd.Series(r, index=list(f["date"].iloc[1:]))
    return pd.DataFrame(cols).sort_index() if cols else pd.DataFrame()


def window_stats(panel: pd.DataFrame, members: list[str], weighting: str) -> dict | None:
    """Volatility and drawdown of one window (the panel's rows) for the members with enough returns; None when too few qualify."""
    fn, min_n = WEIGHTERS[weighting]
    sub = panel[[m for m in members if m in panel.columns]]
    ok = [c for c in sub.columns if sub[c].notna().sum() >= MIN_COVERAGE * len(sub)]
    if len(ok) < min_n:
        return None
    r = sub[ok].fillna(0.0).to_numpy(dtype=float)
    w = fn(r)
    pr = r @ w
    return {"vol": ann_vol(pr), "drawdown": max_drawdown(pr), "members": len(ok), "max_weight": float(w.max())}


def portfolio_report(panel: pd.DataFrame, members: list[str], weighting: str) -> dict:
    """Last 250 trading days to as_of, and the rolling 250-day windows (every STEP days back from as_of) across the panel's history."""
    n = len(panel)
    ends = list(range(n, WINDOW - 1, -STEP))
    rows = []
    for e in ends:
        s = window_stats(panel.iloc[e - WINDOW:e], members, weighting)
        if s is not None:
            rows.append({"end": panel.index[e - 1].isoformat(), **s})
    last = rows[0] if rows and ends and rows[0]["end"] == panel.index[n - 1].isoformat() else None
    return {"members_given": len(members), "weighting": weighting, "last_250": last, "windows": len(rows),
            "first_window_end": rows[-1]["end"] if rows else None,
            "rolling_vol": dist(r["vol"] for r in rows), "rolling_drawdown": dist(r["drawdown"] for r in rows),
            "rolling_members": dist(r["members"] for r in rows), "_vols": [r["vol"] for r in rows], "_dds": [r["drawdown"] for r in rows]}


# --- per as_of --------------------------------------------------------------------------------------------------------------------------
def filter_counts(book: ScoreBook, settings: Settings, tickers: Iterable[str] | None = None) -> dict:
    """goal -> level -> {passed, cannot_check, of}, over the scored stocks (or the scored ones among `tickers`)."""
    pool = [t for t in book.universe if tickers is None or t in set(tickers)]
    d = book.as_of.isoformat()
    out = {}
    for g in GOALS:
        out[g] = {}
        for level in LEVELS:
            res = [goal_filter(book.metrics[t].values, d, level, g, settings, book.filter_universe) for t in pool]
            passed = sum(r.passed for r in res)
            cannot = sum("cannot be checked" in r.reason for r in res)
            out[g][level] = {"passed": passed, "cannot_check": cannot, "of": len(pool),
                             "share": round(passed / len(pool), 4) if pool else None}
    return out


def percentile_thresholds(book: ScoreBook, settings: Settings) -> dict:
    """The stock-filter cut-offs at this as_of (D46): the value of vol_250 / max_drawdown_1y at the level's keep share of the scored universe
    (ADVISOR_FILTER_KEEP_SHARE; numpy linear quantile, as in the filters' reasons)."""
    out = {}
    for g, m in FILTER_METRIC.items():
        vals = book.filter_universe.values.get(m, ())
        out[g] = {level: (None if (c := cutoff_value(vals, keep_share(g, level, settings))) is None else round(c, 2)) for level in LEVELS}
    return out


def proxy_summary(proxy) -> dict:
    sizes = sorted((len(m) for m in proxy.members.values()), reverse=True)
    return {"groups": len(sizes), "sizes": sizes, "singletons": sum(x == 1 for x in sizes), "in_groups_of_2_plus": sum(x for x in sizes if x > 1),
            "largest5": {lab: list(m) for lab, m in list(proxy.members.items())[:5]}, "min_corr": proxy.min_corr, "used_corr": proxy.used_corr,
            "cap_raised": proxy.cap_raised, "max_share": proxy.max_share, "max_size": proxy.max_size, "market_removed": proxy.market_removed,
            "note": proxy.note}


def proxy_extras(book: ScoreBook, settings: Settings) -> dict:
    """Residual-correlation distribution, B2's method for comparison, and the groups at other thresholds (information only)."""
    returns = {t: book.metrics[t].returns_1y for t in book.universe}
    _, c = correlation_matrix(returns, book.as_of, settings.advisor_cluster_min_overlap, remove_market=True)
    _, raw = correlation_matrix(returns, book.as_of, settings.advisor_cluster_min_overlap, remove_market=False)
    iu = np.triu_indices(len(c), k=1)

    def short(px) -> dict:
        x = proxy_summary(px)
        return {k: x[k] for k in ("groups", "singletons", "in_groups_of_2_plus", "used_corr", "cap_raised")} | {"largest5_sizes": x["sizes"][:5]}

    sens = {}
    for th in SENSITIVITY_CORR:
        sens[f"{th:g}"] = short(correlation_groups(returns, book.as_of, th, settings.advisor_cluster_min_overlap,
                                                   settings.advisor_cluster_max_share, settings.advisor_cluster_cap_step))
    b2 = correlation_groups(returns, book.as_of, settings.advisor_cluster_min_corr, settings.advisor_cluster_min_overlap, None,
                            settings.advisor_cluster_cap_step, remove_market=False)
    return {"residual_corr": dist(c[iu]), "raw_corr": dist(raw[iu]), "b2_method_raw_no_cap": short(b2), "sensitivity_with_cap": sens}


def fallback_check(debatable_counts: Mapping[str, Mapping[str, dict]]) -> list[dict]:
    """Every filtered goal x level where fewer than FALLBACK_MIN debatable stocks pass (B2c asks to say so plainly; no fallback is applied)."""
    return [{"goal": g, "level": lv, "debatable_passing": debatable_counts[g][lv]["passed"], "of": debatable_counts[g][lv]["of"]}
            for g in FILTER_GOALS for lv in LEVELS if debatable_counts[g][lv]["passed"] < FALLBACK_MIN]


def analyse(frames: Mapping[str, pd.DataFrame], as_of: date, candidates: list[str], debate: list[str], settings: Settings,
            price_source: str) -> tuple[ScoreBook, dict, dict]:
    t0 = time.perf_counter()
    book = build_scorebook({t: frames.get(t) for t in candidates}, as_of, settings, price_source)
    secs = time.perf_counter() - t0
    flags = Counter(f["code"] for t in book.universe for f in book.metrics[t].flags)
    stocks = {"candidates": len(candidates), "scored": len(book.universe), "not_scored": len(book.excluded),
              "flags": {c: flags.get(c, 0) for c in FLAG_CODES}, "scorebook_seconds": round(secs, 2),
              "debatable_scored": sum(t in book.metrics for t in debate),
              "distribution": {m: dist(book.metrics[t].values[m] for t in book.universe) for m in DIST_METRICS}}
    filters = {"universe": filter_counts(book, settings), "debatable": filter_counts(book, settings, debate)}

    liquid = sorted(book.universe, key=lambda t: (-(book.metrics[t].values["median_value_20"] or 0.0), t))[:N_LIQUID]
    debate_have = [t for t in debate if t in frames]
    t1 = time.perf_counter()
    panel = returns_panel(frames, set(book.universe) | set(debate_have), as_of, settings)
    ports = {"a_equal_all": portfolio_report(panel, list(book.universe), "equal"),
             "b_equal_liquid10": portfolio_report(panel, liquid, "equal"),
             "c_minvar_debate25": portfolio_report(panel, debate_have, "minvar"),
             "d_invvol_debate25": portfolio_report(panel, debate_have, "invvol")}
    proxy = book.proxy
    rep = {"as_of": as_of.isoformat(), "price_source": price_source, "stocks": stocks, "filters": filters,
           "portfolio_seconds": round(time.perf_counter() - t1, 2), "liquid10": liquid, "portfolios": ports,
           "proxy": proxy_summary(proxy), "proxy_extras": proxy_extras(book, settings),
           "percentile_thresholds": percentile_thresholds(book, settings), "fallback": fallback_check(filters["debatable"])}
    return book, rep, dict(proxy.groups)


def top10(book: ScoreBook, settings: Settings, names: Mapping[str, str], debate: Iterable[str]) -> dict:
    deb, d = set(debate), book.as_of.isoformat()
    out = {}
    for g in GOALS:
        scored = [(t, overall_score(book.families[t], g, settings)[0]) for t in book.universe]
        scored = sorted([x for x in scored if x[1] is not None], key=lambda x: (-x[1], x[0]))[:10]
        out[g] = [{"ticker": t, "name": names.get(t, ""), "score": round(s, 1), "debatable": t in deb,
                   "passes": {lv: goal_filter(book.metrics[t].values, d, lv, g, settings, book.filter_universe).passed for lv in LEVELS}}
                  for t, s in scored]
    return out


def ic_all_goals(frames: Mapping[str, pd.DataFrame], candidates: list[str], last: date, settings: Settings, source: str) -> dict:
    """Monthly Spearman IC of each goal's overall score vs the next month's clean return, one scorebook per month-end (shared by the goals)."""
    from scripts.advisor_ic import month_ends, period_return, spearman

    fr = {t: frames[t][frames[t]["date"] <= last].sort_values("date").reset_index(drop=True) for t in candidates if t in frames}
    ends = month_ends(fr)
    rows = {g: [] for g in GOALS}
    t0 = time.perf_counter()
    for start, end in zip(ends, ends[1:]):
        book = build_scorebook(fr, start, settings, source)
        if not book.universe:
            continue
        rets = {t: period_return(fr[t], start, end, settings) for t in book.universe}
        for g in GOALS:
            pairs = [(overall_score(book.families[t], g, settings)[0], rets[t]) for t in book.universe]
            pairs = [(s, r) for s, r in pairs if s is not None and r is not None]
            ic = spearman([p[0] for p in pairs], [p[1] for p in pairs])
            rows[g].append({"score_date": start.isoformat(), "return_to": end.isoformat(), "n": len(pairs), "ic": None if ic is None else round(ic, 4)})
    out = {}
    for g in GOALS:
        ics = [r["ic"] for r in rows[g] if r["ic"] is not None]
        m = len(ics)
        mean = float(np.mean(ics)) if m else None
        sd = float(np.std(ics, ddof=1)) if m >= 2 else None
        ns = [r["n"] for r in rows[g] if r["ic"] is not None]
        out[g] = {"months": m, "mean_ic": None if mean is None else round(mean, 4), "sd_ic": None if sd is None else round(sd, 4),
                  "t_stat": round(mean / (sd / math.sqrt(m)), 2) if m >= 2 and sd else None,
                  "share_positive": round(sum(x > 0 for x in ics) / m, 3) if m else None,
                  "stocks_per_month": dist(ns), "first": rows[g][0]["score_date"] if rows[g] else None,
                  "last": rows[g][-1]["score_date"] if rows[g] else None, "rows": rows[g]}
    return {"seconds": round(time.perf_counter() - t0, 1), "by_goal": out,
            "note": "Spearman IC of the overall fit score vs the next month's return; candidates are today's KSE-100 (survivorship); "
                    "reported as it comes out; no weight, threshold or band is changed because of it."}


def propose_bands(port_reports: Mapping[str, dict]) -> dict:
    """The rule: pool the rolling-window volatility (and drawdown) of the reference portfolios; the 5th to 95th percentile is the achievable
    range; conservative = its lowest third, moderate = the middle third, aggressive = the top third. Rounded to the nearest 0.5."""
    def thirds(values: list[float]) -> tuple[float, float, float, float, dict]:
        lo, hi = (float(x) for x in np.quantile(values, [0.05, 0.95]))
        step = (hi - lo) / 3
        r = lambda x: round(x * 2) / 2   # noqa: E731
        return r(lo), r(lo + step), r(lo + 2 * step), r(hi), {"p5": round(lo, 2), "p95": round(hi, 2), "n": len(values)}

    vols = [v for p in port_reports.values() for v in p["_vols"]]
    dds = [v for p in port_reports.values() for v in p["_dds"]]
    v0, v1, v2, v3, vinfo = thirds(vols)
    d0, d1, d2, d3, dinfo = thirds(dds)
    bands = {"conservative": {"vol_low": v0, "vol_high": v1, "drawdown_low": d0, "drawdown_high": d1},
             "moderate": {"vol_low": v1, "vol_high": v2, "drawdown_low": d1, "drawdown_high": d2},
             "aggressive": {"vol_low": v2, "vol_high": v3, "drawdown_low": d2, "drawdown_high": d3}}
    return {"bands": bands, "vol_range": vinfo, "drawdown_range": dinfo,
            "rule": "pooled rolling 250-day windows of the four reference portfolios; 5th to 95th percentile = achievable range; thirds; rounded to 0.5"}


# --- input ------------------------------------------------------------------------------------------------------------------------------
def database_frames(settings: Settings, tickers: list[str]) -> tuple[dict[str, pd.DataFrame], str]:
    """One read-only query for every ticker (Mizan DbPrices.warm), through the existing reader settings. The URL is never printed."""
    from app.portfolio.prices_db import DbPriceFrames, prices_from_database

    if not prices_from_database(settings):
        raise SystemExit("the database settings are not configured (EVIDENCE_SOURCE=mizan, MIZAN_EVIDENCE_SOURCE=database, MIZAN_DATABASE_URL)")
    frames = DbPriceFrames.from_settings(settings).frames(tickers)
    latest = max(f["date"].iloc[-1] for f in frames.values())
    return frames, f"evidence.prices to {latest.isoformat()}"


def csv_frames(folder: Path) -> dict[str, pd.DataFrame]:
    from scripts.advisor_ic import csv_frames as read
    return read(folder)


def load_names(settings: Settings) -> dict[str, str]:
    p = Path(settings.mizan_root) / "data" / "kse100_names.json"
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8"))
    return {t.upper(): (v[0] if isinstance(v, list) and v else str(v)) for t, v in raw.items()}


def run(frames: Mapping[str, pd.DataFrame], as_ofs: list[date], candidates: list[str], debate: list[str], settings: Settings, source: str,
        names: Mapping[str, str], with_ic: bool = True) -> dict:
    reports, groups, books = [], {}, {}
    for d in as_ofs:
        book, rep, grp = analyse(frames, d, candidates, debate, settings, source)
        reports.append(rep)
        groups[d.isoformat()] = grp
        books[d] = book
    first = as_ofs[0]
    stability = []
    keys = list(groups)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            stability.append({"a": a, "b": b, "adjusted_rand": None if (x := adjusted_rand(groups[a], groups[b])) is None else round(x, 4),
                              **pair_overlap(groups[a], groups[b])})
    proposal = propose_bands(reports[0]["portfolios"])            # the D45 rule re-applied (a check that the configured bands still follow it)
    worst = max(1 - c["share"] for r in reports for g in FILTER_GOALS for c in r["filters"]["universe"][g].values() if c["share"] is not None)
    proposal["max_excluded_share_current"] = round(worst, 4)
    out = {"price_source": source, "as_of": [d.isoformat() for d in as_ofs], "candidates": len(candidates), "debatable": len(debate),
           "settings_used": {"risk_bands": settings.advisor_risk_bands, "stability_band_point": settings.advisor_stability_band_point,
                             "filter_keep_share": settings.advisor_filter_keep_share,
                             "cluster_min_corr": settings.advisor_cluster_min_corr, "cluster_min_overlap": settings.advisor_cluster_min_overlap,
                             "cluster_max_share": settings.advisor_cluster_max_share, "cluster_cap_step": settings.advisor_cluster_cap_step},
           "per_as_of": reports, "proxy_stability": stability, "top10": top10(books[first], settings, names, debate), "proposal": proposal}
    if with_ic:
        out["ic"] = ic_all_goals(frames, candidates, first, settings, source)
    for r in out["per_as_of"]:
        for p in r["portfolios"].values():
            p.pop("_vols", None)
            p.pop("_dds", None)
    return out


# --- printing ---------------------------------------------------------------------------------------------------------------------------
def _d(x: dict, scale: float = 1.0, fmt: str = "{:.1f}") -> str:
    if not x.get("n"):
        return "n 0"
    return f"n {x['n']}: " + " / ".join(fmt.format(x[k] / scale) for k in ("min", "p10", "p50", "p90", "max"))


def print_report(res: dict) -> None:
    print(f"prices: {res['price_source']}; candidates {res['candidates']}; debatable {res['debatable']}")
    for r in res["per_as_of"]:
        s = r["stocks"]
        print(f"\n== as_of {r['as_of']}: scored {s['scored']} of {s['candidates']} (debatable scored {s['debatable_scored']}); "
              f"scorebook {s['scorebook_seconds']} s; portfolios {r['portfolio_seconds']} s")
        print("  flags: " + ", ".join(f"{k} {v}" for k, v in s["flags"].items()))
        print(f"  vol_250 % (min/p10/p50/p90/max) {_d(s['distribution']['vol_250'])}")
        print(f"  max_drawdown_1y % {_d(s['distribution']['max_drawdown_1y'])}")
        print(f"  median_value_20 PKR m {_d(s['distribution']['median_value_20'], 1e6)}")
        for g in FILTER_GOALS:
            c = r["filters"]["universe"][g]
            print(f"  {g}: " + "; ".join(f"{lv} {c[lv]['passed']}/{c[lv]['of']} ({100 * c[lv]['share']:.0f} %)" for lv in LEVELS))
        print("  debatable passing (goal: cons/mod/aggr): " + "; ".join(
            f"{g} " + "/".join(str(r['filters']['debatable'][g][lv]['passed']) for lv in LEVELS) for g in GOALS))
        for k, p in r["portfolios"].items():
            last = p["last_250"]
            lt = f"last 250: vol {last['vol']:.1f} %, dd {last['drawdown']:.1f} % ({last['members']} members)" if last else "last 250: n/a"
            print(f"  {k}: {lt}; {p['windows']} windows from {p['first_window_end']}: vol {_d(p['rolling_vol'])}; dd {_d(p['rolling_drawdown'])}")
        print("  cut-offs (cons/mod/aggr): " + "; ".join(f"{g} " + "/".join(str(r['percentile_thresholds'][g][lv]) for lv in LEVELS)
                                                         for g in FILTER_GOALS))
        for f in r["fallback"]:
            print(f"  FALLBACK NEEDED: {f['goal']} at {f['level']}: {f['debatable_passing']} debatable stocks pass (fewer than {FALLBACK_MIN})")
        px = r["proxy"]
        print(f"  proxy: {px['groups']} groups, sizes {px['sizes'][:12]}{' ...' if len(px['sizes']) > 12 else ''}, singletons {px['singletons']}; "
              f"threshold {px['min_corr']} -> used {px['used_corr']} (cap {px['max_size']} stocks, raised: {px['cap_raised']})")
        for lab, ms in px["largest5"].items():
            print(f"    {lab} ({len(ms)}): {', '.join(ms)}")
        ex = r["proxy_extras"]
        print(f"  residual corr pairs {_d(ex['residual_corr'], fmt='{:.2f}')}; raw {_d(ex['raw_corr'], fmt='{:.2f}')}")
        b2 = ex["b2_method_raw_no_cap"]
        print(f"  B2 method (raw, no cap): {b2['groups']} groups, largest {b2['largest5_sizes']}")
        print("  sensitivity (threshold: groups / in groups of 2+ / largest / used): " + "; ".join(
            f"{k}: {v['groups']} / {v['in_groups_of_2_plus']} / {v['largest5_sizes'][:3]} / {v['used_corr']}" for k, v in ex["sensitivity_with_cap"].items()))
    for s in res["proxy_stability"]:
        print(f"proxy stability {s['a']} vs {s['b']}: ARI {s['adjusted_rand']}, same-group pairs {s['pairs_a']} / {s['pairs_b']}, both "
              f"{s['pairs_both']} (Jaccard {s['jaccard']}) on {s['common_stocks']} stocks")
    print(f"\ntop 10 per goal at {res['as_of'][0]}:")
    for g, rows in res["top10"].items():
        print(f"  {g}: " + ", ".join(f"{x['ticker']} {x['score']}" for x in rows))
    p = res["proposal"]
    print(f"\nproposal ({p['rule']}): vol range {p['vol_range']}, drawdown range {p['drawdown_range']}")
    for lv, b in p["bands"].items():
        print(f"  {lv}: vol {b['vol_low']} to {b['vol_high']}, drawdown {b['drawdown_low']} to {b['drawdown_high']}")
    print(f"  most excluded by a filter (percentile rule, D46): {100 * p['max_excluded_share_current']:.0f} %")
    if "ic" in res:
        print(f"\nIC ({res['ic']['seconds']} s):")
        for g, x in res["ic"]["by_goal"].items():
            print(f"  {g}: months {x['months']} ({x['first']} to {x['last']}), mean {x['mean_ic']}, sd {x['sd_ic']}, t {x['t_stat']}, "
                  f"positive {x['share_positive']}, stocks/month {_d(x['stocks_per_month'], fmt='{:.0f}')}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--database", action="store_true")
    src.add_argument("--csv-dir", type=Path)
    src.add_argument("--synthetic", type=int, metavar="N_STOCKS")
    ap.add_argument("--days", type=int, default=900)
    ap.add_argument("--as-of", action="append", type=date.fromisoformat)
    ap.add_argument("--no-ic", action="store_true")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    as_ofs = a.as_of or list(DEFAULT_AS_OF)
    if a.database:
        from app.data.tickers import load_universe

        settings = Settings()                       # the existing settings (backend/.env); nothing from them is printed
        names = load_names(settings)
        debate = sorted(load_universe().tickers())
        candidates = sorted(names) or debate
        t0 = time.perf_counter()
        frames, source = database_frames(settings, sorted(set(candidates) | set(debate)))
        print(f"read {len(frames)} tickers' prices in one query, {time.perf_counter() - t0:.1f} s")
    else:
        settings = Settings(_env_file=None)         # never reads backend/.env
        if a.synthetic is not None:
            from scripts.advisor_ic import synthetic_frames
            frames, source = synthetic_frames(a.synthetic, a.days), f"synthetic fixture ({a.synthetic} stocks, {a.days} days, seeded)"
        else:
            frames, source = csv_frames(a.csv_dir), f"csv files in {a.csv_dir.name}"
        names, candidates = {}, sorted(frames)
        debate = candidates[:25]                    # stand-in for universe.json (the fixture's tickers are not real)
    res = run(frames, as_ofs, candidates, debate, settings, source, names, with_ic=not a.no_ic)
    print_report(res)
    if a.json:
        a.json.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
