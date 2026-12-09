"""Stock scorecards from prices only (advisor build plan B2; advisor-plan.md section 2; method and every window: docs/advisor/advisor-scorecard.md).

Three layers, so a change of risk level or goal never recomputes anything expensive (advisor-plan-v2 section 1):

1. `compute_metrics(frame, as_of, settings)`: one stock's raw metrics from its daily prices dated on or before as_of (rows after as_of are dropped
   first, so nothing later can leak in). Pure and deterministic.
2. `build_scorebook(frames, as_of, settings, price_source)`: the scoring universe (>= SCORING_MIN_DAYS trading days, B1), every metric's
   percentile within it, the family scores, the correlation-group sector proxy (market move removed, size cap; D46), the universe's
   distribution for the goal filters and one evidence-style item per stock
   (`<TICKER>-SCORE-<as_of>`). Computed ONCE per as_of; takes no risk level and no goal on purpose. Kept in memory: on the `ScoreBook` object, and
   `AdvisorData.scorebook(as_of)` caches one book per as_of for the life of that object (nothing is written to a database or the debate store).
3. `scorecard(book, ticker, risk_level, goal)` and `rank(book, risk_level, goal)`: the user-facing views. They read the book and only weight and
   filter: goal weights renormalised over the families that are scored, the goal's filter (a percentile within the scoring universe, D46),
   the risk band.

Prices are the closes PSX printed. Bonus / split breaks are found with the repo's corporate-action rules (app/data/quant/corporate_actions.py, D27)
on the repo's dated price-limit schedule (app/data/quant/limits.py, D28): a break a clean ratio explains counts only its residual move (the earlier
volume is scaled by the factor); a break no ratio explains is left out (its day is not a return) and flagged. All path metrics (volatility,
drawdown, VaR, returns, moving averages) use that clean daily return series; traded value uses the printed close x printed volume.

The score is a FIT score (percentile 100 = the best of the scored stocks on that metric for the user), not a return forecast; whether it predicts
anything is measured by scripts/advisor_ic.py, not assumed. No model is called here and nothing is fetched.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Mapping

import numpy as np
import pandas as pd

from app.advisor.goals import (FAMILIES, GOALS, NOT_SCORED_REASONS, SCORED_FAMILIES, FilterResult, FilterUniverse, check_goal, filter_universe,
                               goal_filter)
from app.advisor.riskband import RiskBand, band_for, to_risk_level
from app.advisor.sector_proxy import SectorProxy, correlation_groups
from app.core.config import Settings
from app.data.quant.corporate_actions import find_events
from app.data.quant.limits import PriceLimitSchedule, limits_for
from app.schemas import EvidenceItem

YEAR = 250                    # trading days in a year (annualisation and the 1-year windows)
MONTH = 21                    # trading days in a month
THREE_YEARS = 3 * YEAR
ROWS_KEPT = THREE_YEARS + 1   # the longest window needs 750 daily returns = 751 prices
ANNUAL = math.sqrt(YEAR)


@dataclass(frozen=True)
class Metric:
    name: str
    family: str
    higher_is_better: bool
    unit: str
    window: str
    label: str


METRICS: tuple[Metric, ...] = (
    Metric("vol_20", "risk", False, "% a year", "last 20 daily returns", "20-day volatility"),
    Metric("vol_60", "risk", False, "% a year", "last 60 daily returns", "60-day volatility"),
    Metric("vol_250", "risk", False, "% a year", "last 250 daily returns", "250-day volatility"),
    Metric("downside_dev_250", "risk", False, "% a year", "last 250 daily returns", "downside deviation"),
    Metric("max_drawdown_1y", "risk", False, "%", "last 250 daily returns", "worst drawdown over 1 year"),
    Metric("max_drawdown_3y", "risk", False, "%", "last 750 daily returns", "worst drawdown over 3 years"),
    Metric("var_95", "risk", False, "% a day", "last 250 daily returns", "95 % one-day historical VaR"),
    Metric("cvar_95", "risk", False, "% a day", "last 250 daily returns", "95 % one-day historical CVaR"),
    Metric("median_value_20", "liquidity", True, "PKR", "last 20 trading days", "20-day median traded value"),
    Metric("low_volume_share", "liquidity", False, "% of days", "last 250 trading days", "share of low-volume days"),
    Metric("limit_days_250", "liquidity", False, "days", "last 250 daily returns", "days at the price limit"),
    Metric("days_since_last_trade", "liquidity", False, "calendar days", "to as_of", "days since the last trade"),
    Metric("ret_1m", "trend", True, "%", "last 21 trading days", "1-month return"),
    Metric("ret_3m", "trend", True, "%", "last 63 trading days", "3-month return"),
    Metric("ret_6m", "trend", True, "%", "last 126 trading days", "6-month return"),
    Metric("ret_12m", "trend", True, "%", "last 250 trading days", "12-month return"),
    Metric("mom_12_1", "trend", True, "%", "from 250 to 21 trading days ago", "12-minus-1-month momentum"),
    Metric("px_vs_sma50", "trend", True, "%", "last 50 trading days", "price vs its 50-day average"),
    Metric("px_vs_sma200", "trend", True, "%", "last 200 trading days", "price vs its 200-day average"),
)
METRIC = {m.name: m for m in METRICS}


# --- 1. one stock --------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class TickerMetrics:
    ticker: str
    as_of: date
    days: int                                   # trading days with a price dated on or before as_of (whole history)
    first_date: date | None
    last_date: date | None                      # newest price on or before as_of
    last_close: float | None                    # printed close on last_date (PKR)
    values: dict[str, float | None]             # metric name -> value (None: not computable, never zero-filled)
    flags: tuple[dict, ...]                     # data-quality flags: {"code", "detail"}
    returns_1y: pd.Series = field(repr=False, compare=False)    # clean daily returns of the last 250 return days (index: date), for the proxy


def _f(x) -> float | None:
    return None if x is None or not np.isfinite(x) else float(x)


def clean_returns(frame: pd.DataFrame, settings: Settings) -> tuple[np.ndarray, np.ndarray, list]:
    """(daily returns aligned to rows 1..n-1, volume in today's share units, corporate events) of a frame cut at as_of, oldest first.
    A matched bonus / split day counts its residual move; an unmatched break day is NaN (not a return)."""
    close = frame["close"].to_numpy(dtype=float)
    volume = frame["volume"].to_numpy(dtype=float)
    schedule = PriceLimitSchedule(settings.price_limit_schedule)
    events = find_events(frame, limits_for(frame["date"], settings.price_limit_pct, schedule), settings.jump_tolerance_pct,
                         settings.adjust_residual_pct)
    r = close[1:] / close[:-1] - 1 if len(close) > 1 else np.array([], dtype=float)
    later = np.ones(len(close))
    for e in events:
        if e.matched:
            r[e.index - 1] = close[e.index] * e.factor / close[e.index - 1] - 1
            later[:e.index] *= e.factor
        else:
            r[e.index - 1] = np.nan
    return r, volume * later, events


def growth_index(r: np.ndarray) -> np.ndarray:
    """Growth of 1 along the clean returns (a left-out day counts as no move)."""
    return np.concatenate([[1.0], np.cumprod(1 + np.nan_to_num(r, nan=0.0))])


def _vol(r: np.ndarray, n: int) -> float | None:
    if len(r) < n:
        return None
    w = r[-n:]
    w = w[np.isfinite(w)]
    return _f(np.std(w, ddof=1) * ANNUAL * 100) if len(w) >= 2 else None


def _drawdown(idx: np.ndarray, n: int) -> float | None:
    if len(idx) < n + 1:
        return None
    seg = idx[-(n + 1):]
    return _f(np.max(1 - seg / np.maximum.accumulate(seg)) * 100)


def _ret(idx: np.ndarray, n: int, skip: int = 0) -> float | None:
    if len(idx) < n + 1:
        return None
    return _f((idx[-1 - skip] / idx[-1 - n] - 1) * 100)


def compute_metrics(frame: pd.DataFrame, ticker: str, as_of: date, settings: Settings) -> TickerMetrics:
    """Raw metrics of one stock at as_of. `frame` has columns date, open, high, low, close, volume (oldest first); rows after as_of are ignored."""
    t = ticker.strip().upper()
    full = frame[frame["date"] <= as_of].sort_values("date").reset_index(drop=True)
    days = len(full)
    if not days:
        return TickerMetrics(t, as_of, 0, None, None, None, {m.name: None for m in METRICS},
                             ({"code": "no_prices", "detail": f"no price dated on or before {as_of.isoformat()}"},), pd.Series(dtype=float))
    f = full.tail(ROWS_KEPT).reset_index(drop=True)
    dates = list(f["date"])
    close = f["close"].to_numpy(dtype=float)
    raw_volume = f["volume"].to_numpy(dtype=float)
    r, adj_volume, events = clean_returns(f, settings)
    idx = growth_index(r)
    v: dict[str, float | None] = {}

    v["vol_20"], v["vol_60"], v["vol_250"] = _vol(r, 20), _vol(r, 60), _vol(r, YEAR)
    if len(r) >= YEAR:
        w = r[-YEAR:]
        w = w[np.isfinite(w)]
        v["downside_dev_250"] = _f(math.sqrt(np.mean(np.minimum(w, 0) ** 2)) * ANNUAL * 100) if len(w) else None
        if len(w):
            q = float(np.quantile(w, 0.05))
            v["var_95"], v["cvar_95"] = _f(-q * 100), _f(-np.mean(w[w <= q]) * 100)
        else:
            v["var_95"] = v["cvar_95"] = None
    else:
        v["downside_dev_250"] = v["var_95"] = v["cvar_95"] = None
    v["max_drawdown_1y"], v["max_drawdown_3y"] = _drawdown(idx, YEAR), _drawdown(idx, THREE_YEARS)

    v["median_value_20"] = _f(np.median(close[-20:] * raw_volume[-20:])) if len(f) >= 20 else None
    if len(f) >= YEAR:
        av = adj_volume[-YEAR:]
        med = float(np.median(av))
        v["low_volume_share"] = _f(np.mean((av == 0) | (av < settings.advisor_low_volume_fraction * med)) * 100)
    else:
        v["low_volume_share"] = None
    if len(r) >= YEAR:
        lim = limits_for(f["date"], settings.price_limit_pct, PriceLimitSchedule(settings.price_limit_schedule))[1:]
        moves = np.abs(r[-YEAR:]) * 100
        near = lim[-YEAR:] * settings.price_limit_near_fraction
        v["limit_days_250"] = float(np.sum(np.isfinite(moves) & (moves >= near)))
    else:
        v["limit_days_250"] = None
    traded = [d for d, x in zip(dates, raw_volume) if x > 0]
    v["days_since_last_trade"] = float((as_of - traded[-1]).days) if traded else None

    v["ret_1m"], v["ret_3m"], v["ret_6m"], v["ret_12m"] = _ret(idx, MONTH), _ret(idx, 3 * MONTH), _ret(idx, 6 * MONTH), _ret(idx, YEAR)
    v["mom_12_1"] = _ret(idx, YEAR, skip=MONTH)
    for name, n in (("px_vs_sma50", 50), ("px_vs_sma200", 200)):
        v[name] = _f((idx[-1] / np.mean(idx[-n:]) - 1) * 100) if len(f) >= n else None

    flags = _flags(full, f, dates, raw_volume, events, as_of, days, v, settings)
    ret_dates = dates[1:][-YEAR:]
    returns_1y = pd.Series(r[-YEAR:], index=ret_dates, dtype=float) if len(r) else pd.Series(dtype=float)
    return TickerMetrics(t, as_of, days, full["date"].iloc[0], dates[-1], float(close[-1]), {m.name: v.get(m.name) for m in METRICS},
                         flags, returns_1y)


def _flags(full, f, dates, raw_volume, events, as_of: date, days: int, v: dict, settings: Settings) -> tuple[dict, ...]:
    out = []
    missing = [m.name for m in METRICS if v.get(m.name) is None]
    if days < ROWS_KEPT:
        out.append({"code": "history_short", "detail": f"{days} trading days of prices to {as_of.isoformat()}; under 3 years ({ROWS_KEPT} needed)"
                                                       + (f"; not computed: {', '.join(missing)}" if missing else "")})
    stale = (as_of - dates[-1]).days
    if stale > settings.advisor_stale_days:
        out.append({"code": "stale_price", "detail": f"last price {dates[-1].isoformat()}, {stale} calendar days before {as_of.isoformat()} "
                                                     f"(more than {settings.advisor_stale_days})"})
    recent = dates[-(YEAR + 1):]
    gaps = [(a, b) for a, b in zip(recent, recent[1:]) if (b - a).days > settings.advisor_gap_days]
    if gaps:
        a, b = max(gaps, key=lambda g: (g[1] - g[0]).days)
        out.append({"code": "gaps", "detail": f"{len(gaps)} gap(s) of more than {settings.advisor_gap_days} calendar days between price rows in "
                                              f"the last year to {as_of.isoformat()}; longest {a.isoformat()} to {b.isoformat()}"})
    zero = int(np.sum(raw_volume[-YEAR:] == 0))
    if zero:
        out.append({"code": "halts", "detail": f"{zero} day(s) with a price row but no shares traded in the last {min(YEAR, len(raw_volume))} rows "
                                               f"to {as_of.isoformat()} (a halt or suspension is possible)"})
    if events:
        matched = sum(e.matched for e in events)
        out.append({"code": "corporate_action_breaks",
                    "detail": f"{len(events)} suspected bonus / split break(s) in the last {len(f) - 1} daily returns to {as_of.isoformat()} "
                              f"({matched} adjusted by an inferred factor, {len(events) - matched} left out): "
                              + " | ".join(e.label for e in events)})
    return tuple(out)


# --- 2. the universe at one as_of ---------------------------------------------------------------------------------------------------------
def percentile_ranks(values: Mapping[str, float | None], higher_is_better: bool) -> dict[str, float]:
    """Percentile of each non-missing value among the non-missing values, oriented so 100 = best for the user and 0 = worst:
    100 x (values worse than it + half of the OTHER values equal to it) / (n - 1). One value alone gets 50. Missing values get none."""
    vals = {t: x for t, x in values.items() if x is not None and np.isfinite(x)}
    n = len(vals)
    if n == 0:
        return {}
    if n == 1:
        return {t: 50.0 for t in vals}
    arr = np.array(list(vals.values()), dtype=float)
    out = {}
    for t, x in vals.items():
        worse = np.sum(arr < x) if higher_is_better else np.sum(arr > x)
        ties = np.sum(arr == x) - 1
        out[t] = float(100.0 * (worse + 0.5 * ties) / (n - 1))
    return out


def family_scores(pcts: Mapping[str, float]) -> tuple[dict[str, float], dict[str, str]]:
    """(family -> mean of the stock's metric percentiles in it, family -> reason it is missing for this stock)."""
    scores, missing = {}, {}
    for fam in SCORED_FAMILIES:
        got = [pcts[m.name] for m in METRICS if m.family == fam and m.name in pcts]
        if got:
            scores[fam] = float(np.mean(got))
        else:
            missing[fam] = "no metric of this family could be computed for this stock (history too short)"
    return scores, missing


def overall_score(families: Mapping[str, float], goal: str, settings: Settings) -> tuple[float | None, dict[str, float]]:
    """(overall fit score 0-100 or None, weights used): the goal's weights over the families this stock HAS, renormalised to sum to 1."""
    w = {f: x for f, x in settings.advisor_goal_weights[goal].items() if x > 0 and f in families}
    total = sum(w.values())
    if total <= 0:
        return None, {}
    used = {f: w[f] / total for f in sorted(w)}
    return float(sum(used[f] * families[f] for f in used)), used


@dataclass(frozen=True)
class ScoreBook:
    """Everything computed once for one as_of (goal and risk level free). Read it through `scorecard` and `rank`."""

    as_of: date
    price_source: str                                  # MarketData.name, e.g. "evidence.prices to 2026-12-08"
    universe: tuple[str, ...]                          # the scoring universe at as_of
    excluded: dict[str, str]                           # ticker -> why it is not scored
    metrics: dict[str, TickerMetrics]
    percentiles: dict[str, dict[str, float]]           # ticker -> metric -> percentile
    families: dict[str, dict[str, float]]              # ticker -> family -> score
    family_missing: dict[str, dict[str, str]]          # ticker -> scored family missing for it -> reason
    proxy: SectorProxy
    filter_universe: FilterUniverse                    # the universe's vol_250 / max_drawdown_1y distribution for the goal filters (D46)
    items: dict[str, EvidenceItem]                     # ticker -> its <T>-SCORE-<as_of> item
    settings: Settings = field(repr=False, compare=False)

    @property
    def source(self) -> str:
        return f"computed from {self.price_source}"

    def item_id(self, ticker: str) -> str:
        return score_id(ticker, self.as_of)


def score_id(ticker: str, as_of: date) -> str:
    return f"{ticker.strip().upper()}-SCORE-{as_of.isoformat()}"


def build_scorebook(frames: Mapping[str, pd.DataFrame | None], as_of: date, settings: Settings, price_source: str) -> ScoreBook:
    """Score every stock with at least SCORING_MIN_DAYS trading days up to as_of. `frames` may hold later rows: they are cut here."""
    from app.advisor.data import scoring_universe

    cut = {t.strip().upper(): (f[f["date"] <= as_of].sort_values("date").reset_index(drop=True) if f is not None else None)
           for t, f in frames.items()}
    universe, _, excluded = scoring_universe(cut, as_of, settings.scoring_min_days)
    metrics = {t: compute_metrics(cut[t], t, as_of, settings) for t in universe}
    pcts: dict[str, dict[str, float]] = {t: {} for t in universe}
    for m in METRICS:
        for t, p in percentile_ranks({t: metrics[t].values[m.name] for t in universe}, m.higher_is_better).items():
            pcts[t][m.name] = p
    fams, fam_missing = {}, {}
    for t in universe:
        fams[t], fam_missing[t] = family_scores(pcts[t])
    proxy = correlation_groups({t: metrics[t].returns_1y for t in universe}, as_of, settings.advisor_cluster_min_corr,
                               settings.advisor_cluster_min_overlap, settings.advisor_cluster_max_share, settings.advisor_cluster_cap_step)
    fu = filter_universe({t: metrics[t].values for t in universe}, as_of.isoformat())
    book = ScoreBook(as_of, price_source, universe, excluded, metrics, pcts, fams, fam_missing, proxy, fu, {}, settings)
    book.items.update({t: _item(book, t) for t in universe})
    return book


def _fmt(m: Metric, x: float | None) -> str:
    if x is None:
        return f"{m.label}: not computed"
    if m.unit == "PKR":
        return f"{m.label} PKR {x:,.0f}"
    if m.unit in ("days", "calendar days"):
        return f"{m.label} {x:.0f} {m.unit}"
    return f"{m.label} {x:.2f} {m.unit}"


def _item(book: ScoreBook, t: str) -> EvidenceItem:
    """The scorecard as an evidence-style item, so explanations can cite it and a code check can verify its numbers."""
    tm, d = book.metrics[t], book.as_of.isoformat()
    n = len(book.universe)
    values: dict[str, float] = {}
    parts = []
    for fam in SCORED_FAMILIES:
        bits = []
        for m in (m for m in METRICS if m.family == fam):
            x = tm.values[m.name]
            if x is not None:
                values[m.name] = round(x, 4)
            p = book.percentiles[t].get(m.name)
            if p is not None:
                values[f"pct_{m.name}"] = round(p, 2)
            bits.append(_fmt(m, x) + (f" (percentile {p:.1f})" if p is not None else ""))
        fs = book.families[t].get(fam)
        if fs is not None:
            values[f"family_{fam}"] = round(fs, 2)
        parts.append(f"{fam.capitalize()} family score {fs:.1f}: " if fs is not None else f"{fam.capitalize()} not scored: ")
        parts[-1] += "; ".join(bits) + "."
    goal_bits = []
    for g in GOALS:
        s, _ = overall_score(book.families[t], g, book.settings)
        if s is not None:
            values[f"score_{g}"] = round(s, 2)
            goal_bits.append(f"{g} {s:.1f}")
    flags = "; ".join(f["detail"] for f in tm.flags) or "none"
    group = book.proxy.label_of(t)
    text = (f"{t} scorecard as of {d}, {book.source} (last price {tm.last_date.isoformat()}, PKR {tm.last_close:,.2f}; {tm.days} trading days "
            f"to {d}). Every number is as of {d}. Percentiles are within the {n} scored stocks, 100 = best for the investor. "
            + " ".join(parts)
            + f" Overall fit score by goal (0 to 100; a fit score, not a return forecast; weights renormalised over the scored families): "
            + ", ".join(goal_bits) + ". Not scored (no data): " + ", ".join(NOT_SCORED_REASONS) + ". "
            + f"Correlation group {group}. Data quality: {flags}.")
    details = {"as_of": d, "price_source": book.price_source, "last_price_date": tm.last_date.isoformat(), "trading_days": tm.days,
               "scored_universe_size": n, "not_scored": ",".join(NOT_SCORED_REASONS), "sector_proxy": book.proxy.groups.get(t),
               "sector_proxy_note": book.proxy.note, "sector_proxy_threshold": book.proxy.used_corr, "flags": ",".join(f["code"] for f in tm.flags) or None,
               "method": "docs/advisor/advisor-scorecard.md"}
    return EvidenceItem(id=score_id(t, book.as_of), ticker=t, source=book.source, kind="indicator", date=book.as_of, text=text,
                        value=values.get("score_balanced"), values=values, details=details)


# --- 3. views for a user's risk level and goal --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Scorecard:
    ticker: str
    as_of: date
    risk_level: str
    goal: str
    source: str
    evidence_id: str
    last_price_date: date
    last_close: float
    metrics: dict[str, dict]                # name -> {value, unit, window, family, percentile, as_of}
    families: dict[str, float]
    overall: float | None                   # fit score 0-100 for this goal (None: no family of the goal is scored)
    weights_used: dict[str, float]
    not_scored: tuple[dict, ...]            # {"family", "reason", "goal_weight"}
    filter: FilterResult
    band: RiskBand
    sector_proxy: str
    flags: tuple[dict, ...]

    def as_dict(self) -> dict:
        return {"ticker": self.ticker, "as_of": self.as_of.isoformat(), "risk_level": self.risk_level, "goal": self.goal, "source": self.source,
                "evidence_id": self.evidence_id, "last_price_date": self.last_price_date.isoformat(), "last_close_pkr": self.last_close,
                "metrics": self.metrics, "families": self.families, "overall": self.overall, "weights_used": self.weights_used,
                "not_scored": list(self.not_scored), "filter": {"passed": self.filter.passed, "reason": self.filter.reason,
                                                                "skipped": list(self.filter.skipped)},
                "band": self.band.as_dict(), "sector_proxy": self.sector_proxy, "flags": list(self.flags),
                "note": "A fit score from prices only, not a return forecast. Some picks will lose."}


def scorecard(book: ScoreBook, ticker: str, risk_level: str, goal: str, settings: Settings | None = None) -> Scorecard:
    """One stock's scorecard for this risk level and goal. Reads the book only (no metric or percentile is recomputed)."""
    s = settings or book.settings
    t, level, g = ticker.strip().upper(), to_risk_level(risk_level), check_goal(goal)
    if t not in book.metrics:
        why = book.excluded.get(t, "no prices in the data")
        raise KeyError(f"{t} is not scored on {book.as_of.isoformat()}: {why}")
    tm, d = book.metrics[t], book.as_of.isoformat()
    overall, used = overall_score(book.families[t], g, s)
    missing = {f: r for f, r in book.family_missing[t].items()}
    reasons = dict(NOT_SCORED_REASONS)
    reasons.update(missing)
    not_scored = tuple({"family": f, "reason": reasons[f], "goal_weight": float(s.advisor_goal_weights[g].get(f, 0.0))}
                       for f in FAMILIES if f not in book.families[t])
    metrics = {m.name: {"value": tm.values[m.name], "unit": m.unit, "window": m.window, "family": m.family, "label": m.label,
                        "percentile": book.percentiles[t].get(m.name), "higher_is_better": m.higher_is_better, "as_of": d}
               for m in METRICS}
    return Scorecard(t, book.as_of, level, g, book.source, book.item_id(t), tm.last_date, tm.last_close, metrics, dict(book.families[t]), overall,
                     used, not_scored, goal_filter(tm.values, d, level, g, s, book.filter_universe), band_for(level, g, s), book.proxy.label_of(t), tm.flags)


@dataclass(frozen=True)
class RankEntry:
    ticker: str
    overall: float | None
    passed: bool
    reason: str
    evidence_id: str
    sector_proxy: str


@dataclass(frozen=True)
class Ranking:
    as_of: date
    risk_level: str
    goal: str
    source: str
    entries: tuple[RankEntry, ...]          # passed first, then by overall score (high first), then ticker
    skipped_filters: tuple[str, ...]
    not_scored: tuple[dict, ...]

    def passed(self) -> list[str]:
        return [e.ticker for e in self.entries if e.passed]


def rank(book: ScoreBook, risk_level: str, goal: str, settings: Settings | None = None) -> Ranking:
    """Every scored stock for this risk level and goal: the goal's filter, then the overall fit score. Deterministic (ties by ticker)."""
    s = settings or book.settings
    level, g = to_risk_level(risk_level), check_goal(goal)
    d = book.as_of.isoformat()
    entries, skipped = [], set()
    for t in book.universe:
        overall, _ = overall_score(book.families[t], g, s)
        fr = goal_filter(book.metrics[t].values, d, level, g, s, book.filter_universe)
        skipped.update(fr.skipped)
        entries.append(RankEntry(t, overall, fr.passed, fr.reason, book.item_id(t), book.proxy.label_of(t)))
    entries.sort(key=lambda e: (not e.passed, e.overall is None, -(e.overall or 0.0), e.ticker))
    not_scored = tuple({"family": f, "reason": r, "goal_weight": float(s.advisor_goal_weights[g].get(f, 0.0))} for f, r in NOT_SCORED_REASONS.items())
    return Ranking(book.as_of, level, g, book.source, tuple(entries), tuple(sorted(skipped)), not_scored)
