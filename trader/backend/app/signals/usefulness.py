"""Usefulness check (Prompt 4b): rank correlation (information coefficient, IC) between a signal and the NEXT abnormal returns.

Two views, both in-sample over the whole stored history (research only, never used for a prediction):
  1. event level, per event type: signal = direction x magnitude x weight of the event (no decay), against its abnormal return over
     (t0, t0+1] and (t0, t0+5] (the same returns as the event study);
  2. daily: the ticker's tradable qualitative score on day d (cards with effective_day <= d, decayed to d) on days where it is not
     zero, against the abnormal return from the close of d to d+1 and d+5. Five-day windows of neighbouring days overlap, so their
     points are not independent: the interval below is too narrow for them.
IC = Spearman correlation. The 90 % interval is a bootstrap over event days (clusters). A signal with fewer than two distinct
values has no IC. Nothing here shows predictive power: small samples, one market, many types tested at once (some will look
"significant" by chance), and the history is mostly announcement TITLES typed by rules.
"""

import hashlib
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.data.qual.scoring.context import decay
from app.data.qual.scoring.models import ScoredEvent
from app.data.quant.calendar import TradingCalendar
from app.data.quant.limits import PriceLimitSchedule
from app.schemas import MACRO
from app.signals.event_study import EventReturn, abnormal_returns


@dataclass(frozen=True)
class ICResult:
    name: str
    horizon: int
    n: int
    n_days: int
    ic: float | None
    ci90: tuple[float, float] | None
    note: str


def spearman(x: np.ndarray, y: np.ndarray) -> float | None:
    if len(x) < 3 or len(np.unique(x)) < 2 or len(np.unique(y)) < 2:
        return None
    rx, ry = pd.Series(x).rank().to_numpy(), pd.Series(y).rank().to_numpy()
    c = np.corrcoef(rx, ry)[0, 1]
    return None if np.isnan(c) else float(c)


def ic_with_ci(name: str, horizon: int, x: np.ndarray, y: np.ndarray, days: np.ndarray, draws: int = 1000) -> ICResult:
    n, nd = len(x), len(np.unique(days))
    ic = spearman(x, y)
    if ic is None:
        why = "too few points" if n < 3 else "the signal has fewer than two distinct values (no ranking to test)"
        return ICResult(name, horizon, n, nd, None, None, why)
    uniq = np.unique(days)
    rng = np.random.default_rng(int(hashlib.sha256(f"{name}|{horizon}".encode()).hexdigest()[:8], 16))
    pos = {d: np.where(days == d)[0] for d in uniq}
    vals = []
    for _ in range(draws):
        pick = np.concatenate([pos[d] for d in rng.choice(uniq, size=len(uniq), replace=True)])
        v = spearman(x[pick], y[pick])
        if v is not None:
            vals.append(v)
    ci = (float(np.percentile(vals, 5)), float(np.percentile(vals, 95))) if len(vals) >= draws // 2 else None
    note = "too small to trust" if n < 50 or nd < 20 else "small: treat as a hint, not evidence" if n < 200 else ""
    return ICResult(name, horizon, n, nd, round(ic, 4), None if ci is None else (round(ci[0], 4), round(ci[1], 4)), note)


def event_level(events: list[ScoredEvent], returns: list[EventReturn]) -> list[ICResult]:
    by_key = {e.key: e for e in events}
    rows = [(r, by_key[r.key]) for r in returns if r.ar_pct is not None and r.key in by_key and r.classified_by == "rules"]
    out = []
    for et in sorted({r.event_type for r, _ in rows}):
        sub = [(r, e) for r, e in rows if r.event_type == et]
        x = np.array([e.direction * e.magnitude * e.weight for _, e in sub], dtype=float)
        days = np.array([r.t0.toordinal() for r, _ in sub])
        for h in (1, 5):
            out.append(ic_with_ci(et, h, x, np.array([r.ar_pct[h] for r, _ in sub], dtype=float), days))
    return out


def daily_level(events: list[ScoredEvent], closes: dict[str, pd.Series], index: pd.Series, calendar: TradingCalendar,
                limits: PriceLimitSchedule, tolerance_pct: float, half_lives: dict[str, float], lookback_days: int = 90,
                start: date | None = None, end: date | None = None) -> list[ICResult]:
    xs, y1, y5, ds = [], [], [], []
    by_t: dict[str, list[ScoredEvent]] = {}
    for e in events:
        if e.ticker != MACRO and e.novelty > 0:
            by_t.setdefault(e.ticker, []).append(e)
    days = [d for d in calendar.days if (start is None or d >= start) and (end is None or d <= end)]
    for t, evs in by_t.items():
        if t not in closes:
            continue
        evs.sort(key=lambda e: e.effective_day)
        eff = [e.effective_day for e in evs]
        for d in days:
            lo, hi = bisect_left(eff, d - timedelta(days=lookback_days + 10)), bisect_right(eff, d)
            live = [e for e in evs[lo:hi] if (d - e.date).days <= lookback_days]
            if not live:
                continue
            s = sum(e.direction * e.magnitude * e.weight * decay((d - e.date).days, half_lives.get(e.event_type, 5)) for e in live)
            if abs(s) < 1e-9:
                continue
            ar, _, _ = abnormal_returns(d, closes[t], index, calendar, limits, tolerance_pct)
            if ar is None:
                continue
            xs.append(s), y1.append(ar[1]), y5.append(ar[5]), ds.append(d.toordinal())
    x, dd = np.array(xs, dtype=float), np.array(ds)
    return [ic_with_ci("daily qualitative score", 1, x, np.array(y1, dtype=float), dd),
            ic_with_ci("daily qualitative score", 5, x, np.array(y5, dtype=float), dd)]


def report_markdown(event_ics: list[ICResult], daily_ics: list[ICResult], header: str) -> str:
    def row(r: ICResult) -> str:
        ci = f"{r.ci90[0]:+.3f} to {r.ci90[1]:+.3f}" if r.ci90 else "-"
        ic = f"{r.ic:+.3f}" if r.ic is not None else "-"
        return f"| {r.name} | {r.horizon} | {r.n} | {r.n_days} | {ic} | {ci} | {r.note} |"
    head = "| Signal | Horizon (days) | n events | n event days | IC (Spearman) | 90 % interval | Note |\n|---|---|---|---|---|---|---|"
    return "\n".join([header, "", "### Event level, per event type (rule-typed events)", "", head, *map(row, event_ics), "",
                      "### Daily tradable score (all event types together)", "", head, *map(row, daily_ics), ""])
