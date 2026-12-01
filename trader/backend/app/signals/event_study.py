"""Event study and calibration(as_of) (Prompt 4b, docs/qual-quantization.md section 4).

Abnormal return of one event over horizon k (k = 1, 2, 5 PSX trading days):
    AR_k = (close[t0+k] / close[t0] - 1) - (KSE100[t0+k] / KSE100[t0] - 1),  in percent,
where t0 is the event's effective day: the first close at which it could have been traded on (published before the
QUAL_CLOSE_CUTOFF_PKT on a trading day: that day; otherwise, or with no known time: the next trading day's close).
Prices are the raw printed closes. A window in which any one-day stock move exceeds that day's price limit + JUMP_TOLERANCE_PCT
(a suspected split, bonus or large ex-dividend drop) is left out, and so is a window with a missing price. Everything an event's AR
uses lies inside [t0, t0+5], so its value never depends on anything after its own window end.

LOOK-AHEAD GUARD. calibration(as_of) uses ONLY events whose full window ended on or before as_of (t0+5 <= as_of; the same set for
all three horizons), only events typed by RULES (an LLM-typed card borrows the rule-typed calibration of its type), only the primary
of a repeated event (novelty > 0), and never MACRO items (they have no stock-minus-index return). It is therefore a pure filter plus
aggregation: adding prices or events after as_of cannot change it (tests/test_signals_event_study.py).

Statistics per event type (and per outcome bucket, e.g. results:beat): count, mean, median, share above zero and a 90 % bootstrap
interval of the mean. The bootstrap resamples EVENT DAYS (clusters), not events, because several companies often report on the same
day and their returns share that day's market news; seeded from the key, so it is reproducible. A key with fewer than
SIGNALS_MIN_CASES events is "not enough history" and gives no expected move. Mean abnormal returns are averages: individual events
vary widely, and some moved against the average.
"""

import hashlib
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict

from app.data.qual.scoring.models import ScoredEvent
from app.data.quant.calendar import TradingCalendar
from app.data.quant.limits import PriceLimitSchedule
from app.schemas import MACRO

HORIZONS = (1, 2, 5)
WINDOW = max(HORIZONS)


class EventReturn(BaseModel):
    """One event's abnormal returns. Stored in the signal store; filtered by window_end in calibration(as_of)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str
    ticker: str
    event_type: str
    bucket: str | None = None            # e.g. "results:beat"; None when the numbers gave no outcome
    classified_by: str
    t0: date
    window_end: date                     # t0 + 5 trading days
    ar_pct: dict[int, float] | None = None
    reason: str | None = None            # why ar_pct is None


def bucket_of(e: ScoredEvent) -> str | None:
    return f"{e.event_type}:{e.outcome}" if e.outcome and e.event_type in ("results", "dividend_or_bonus") else None


def event_window(t0: date, calendar: TradingCalendar) -> list[date]:
    days = [t0]
    for _ in range(WINDOW):
        days.append(calendar.next_trading_day_after(days[-1]))
    return days


def abnormal_returns(t0: date, stock: pd.Series, index: pd.Series, calendar: TradingCalendar, limits: PriceLimitSchedule,
                     tolerance_pct: float) -> tuple[dict[int, float] | None, str | None, date]:
    """(AR by horizon in %, reason when None, window end). `stock` and `index` are raw closes indexed by date."""
    days = event_window(t0, calendar)
    end = days[-1]
    try:
        s = [float(stock.loc[d]) for d in days]
        m = [float(index.loc[d]) for d in days]
    except KeyError:
        return None, "missing price or index close inside the window", end
    for a, b, d in zip(s, s[1:], days[1:]):
        if a <= 0 or abs(b / a - 1) * 100 > limits.at(d)[0] + tolerance_pct:
            return None, "a one-day move beyond the price limit inside the window (split, bonus or large ex-dividend drop?)", end
    return {k: round(((s[k] / s[0] - 1) - (m[k] / m[0] - 1)) * 100, 4) for k in HORIZONS}, None, end


def event_returns(events: list[ScoredEvent], closes: dict[str, pd.Series], index: pd.Series, calendar: TradingCalendar,
                  limits: PriceLimitSchedule, tolerance_pct: float) -> list[EventReturn]:
    """One row per (ticker, effective day, event type, bucket): repeats (novelty 0) and MACRO items are not events."""
    out, seen = [], set()
    for e in sorted(events, key=lambda e: (e.effective_day, e.ticker, e.key)):
        if e.ticker == MACRO or e.novelty <= 0:
            continue
        k = (e.ticker, e.effective_day, e.event_type, bucket_of(e))
        if k in seen:
            continue
        seen.add(k)
        stock = closes.get(e.ticker)
        if stock is None:
            ar, why, end = None, "no price history for the ticker", event_window(e.effective_day, calendar)[-1]
        else:
            ar, why, end = abnormal_returns(e.effective_day, stock, index, calendar, limits, tolerance_pct)
        out.append(EventReturn(key=e.key, ticker=e.ticker, event_type=e.event_type, bucket=bucket_of(e), classified_by=e.classified_by,
                               t0=e.effective_day, window_end=end, ar_pct=ar, reason=why))
    return out


class HorizonStats(BaseModel):
    n: int
    mean_pct: float | None
    median_pct: float | None
    share_up: float | None
    ci90_low_pct: float | None
    ci90_high_pct: float | None


class CalibrationEntry(BaseModel):
    key: str                              # event type or "event_type:bucket"
    n_cases: int
    n_event_days: int
    status: str                           # "ok" | "not enough history"
    horizons: dict[int, HorizonStats]


class Calibration(BaseModel):
    as_of: date
    min_cases: int
    events_considered: int
    entries: dict[str, CalibrationEntry]
    rule: str = ("only events whose 5-day window ended on or before as_of; rule-typed; primaries only; MACRO excluded; "
                 "abnormal return = stock minus KSE-100; 90 % interval from a bootstrap over event days")


def _seed(key: str, h: int) -> int:
    return int(hashlib.sha256(f"{key}|{h}".encode()).hexdigest()[:8], 16)


def bootstrap_ci(values: np.ndarray, clusters: np.ndarray, draws: int, seed: int) -> tuple[float, float]:
    uniq = np.unique(clusters)
    groups = [values[clusters == c] for c in uniq]
    sums = np.array([g.sum() for g in groups])
    counts = np.array([len(g) for g in groups])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(uniq), size=(draws, len(uniq)))
    means = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return float(np.percentile(means, 5)), float(np.percentile(means, 95))


def stats(rows: list[EventReturn], key: str, min_cases: int, draws: int) -> CalibrationEntry:
    days = np.array([r.t0.toordinal() for r in rows])
    hz = {}
    for h in HORIZONS:
        v = np.array([r.ar_pct[h] for r in rows], dtype=float)
        if len(v) == 0:
            hz[h] = HorizonStats(n=0, mean_pct=None, median_pct=None, share_up=None, ci90_low_pct=None, ci90_high_pct=None)
            continue
        lo, hi = bootstrap_ci(v, days, draws, _seed(key, h)) if len(v) >= 2 else (None, None)
        hz[h] = HorizonStats(n=len(v), mean_pct=round(float(v.mean()), 4), median_pct=round(float(np.median(v)), 4),
                             share_up=round(float((v > 0).mean()), 4), ci90_low_pct=None if lo is None else round(lo, 4),
                             ci90_high_pct=None if hi is None else round(hi, 4))
    n = len(rows)
    return CalibrationEntry(key=key, n_cases=n, n_event_days=len(set(days.tolist())), status="ok" if n >= min_cases else "not enough history",
                            horizons=hz)


def eligible(rows: list[EventReturn], as_of: date) -> list[EventReturn]:
    return [r for r in rows if r.ar_pct is not None and r.window_end <= as_of and r.classified_by == "rules" and r.ticker != MACRO]


def calibration(rows: list[EventReturn], as_of: date, min_cases: int = 20, draws: int = 2000) -> Calibration:
    """Expected moves per event type as they could have been known after the close on as_of (see the module docstring)."""
    use = sorted(eligible(rows, as_of), key=lambda r: (r.t0, r.ticker, r.key))
    groups: dict[str, list[EventReturn]] = {}
    for r in use:
        groups.setdefault(r.event_type, []).append(r)
        if r.bucket:
            groups.setdefault(r.bucket, []).append(r)
    entries = {k: stats(v, k, min_cases, draws) for k, v in sorted(groups.items())}
    return Calibration(as_of=as_of, min_cases=min_cases, events_considered=len(use), entries=entries)


@dataclass(frozen=True)
class ExpectedMove:
    basis: str
    status: str
    n_cases: int
    by_horizon: dict[int, HorizonStats] | None      # None when not enough history


def expected_move(cal: Calibration, event_type: str, bucket: str | None) -> ExpectedMove:
    """The bucket's calibration if it has enough cases, else the event type's, else none (with the counts)."""
    for key in ([bucket] if bucket else []) + [event_type]:
        e = cal.entries.get(key)
        if e and e.status == "ok":
            return ExpectedMove(key, "ok", e.n_cases, e.horizons)
    e = cal.entries.get(bucket or "") or cal.entries.get(event_type)
    return ExpectedMove(event_type if e is None else e.key, "not enough history", e.n_cases if e else 0, None)
