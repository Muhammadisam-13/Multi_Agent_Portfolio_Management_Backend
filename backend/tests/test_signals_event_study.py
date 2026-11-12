"""Event study on hand-made prices, and the look-ahead guard of calibration(as_of)."""

from datetime import date

import pandas as pd
import pytest

from app.data.qual.scoring.models import ScoredEvent
from app.data.quant.calendar import TradingCalendar
from app.data.quant.limits import PriceLimitSchedule
from app.signals.event_study import abnormal_returns, bootstrap_ci, calibration, event_returns, expected_move
from tests.signals_helpers import bdays

DAYS = bdays("2026-01-01", "2026-12-31")
CAL = TradingCalendar(DAYS)
LIMITS = PriceLimitSchedule.constant(10.0)


def sev(ticker: str, day: date, event_type: str = "board_meeting_notice", n: int = 0, outcome: str | None = None,
        classified_by: str = "rules", novelty: float = 1.0) -> ScoredEvent:
    return ScoredEvent(key=f"{ticker}-ANN-{day:%Y%m%d}{n}|{event_type}", source_item_id=f"{ticker}-ANN-{day:%Y%m%d}{n}", ticker=ticker,
                       date=day, effective_day=day, kind="announcement", source="psx_announcements", event_type=event_type, rule="t",
                       classified_by=classified_by, outcome=outcome, title="t", scored_text="t", summary="s", direction=0.0, magnitude=1,
                       relevance=1.0, credibility=0.9, novelty=novelty, uncertainty=0.0, disagreement=0.0)


def series(moves: dict[date, float], level: float = 100.0) -> pd.Series:
    """A price path that is flat except for the given one-day % moves."""
    px, out = level, []
    for d in DAYS:
        px *= 1 + moves.get(d, 0.0) / 100
        out.append(px)
    return pd.Series(out, index=DAYS)


def test_abnormal_return_is_stock_minus_index_over_1_2_5_days():
    t0 = date(2026, 3, 2)                                         # Monday
    stock = series({date(2026, 3, 3): 2.0, date(2026, 3, 4): 1.0, date(2026, 3, 9): -1.0})
    index = series({date(2026, 3, 3): 0.5}, 1000.0)
    ar, why, end = abnormal_returns(t0, stock, index, CAL, LIMITS, 1.0)
    assert why is None and end == date(2026, 3, 9)
    assert ar[1] == pytest.approx(2.0 - 0.5, abs=1e-6)
    assert ar[2] == pytest.approx((1.02 * 1.01 - 1) * 100 - 0.5, abs=1e-6)
    assert ar[5] == pytest.approx((1.02 * 1.01 * 0.99 - 1) * 100 - 0.5, abs=1e-6)


def test_window_with_a_jump_beyond_the_limit_or_a_missing_price_is_left_out():
    t0 = date(2026, 3, 2)
    ar, why, _ = abnormal_returns(t0, series({date(2026, 3, 5): -50.0}), series({}, 1000.0), CAL, LIMITS, 1.0)
    assert ar is None and "price limit" in why
    gap = series({}).drop(date(2026, 3, 4))
    ar, why, _ = abnormal_returns(t0, gap, series({}, 1000.0), CAL, LIMITS, 1.0)
    assert ar is None and "missing" in why


def test_macro_repeats_and_duplicates_are_not_events():
    st, ix = series({}), series({}, 1000.0)
    evs = [sev("OGDC", date(2026, 3, 2)), sev("OGDC", date(2026, 3, 2), n=1), sev("MACRO", date(2026, 3, 2)),
           sev("OGDC", date(2026, 3, 3), novelty=0.0)]
    rows = event_returns(evs, {"OGDC": st}, ix, CAL, LIMITS, 1.0)
    assert len(rows) == 1 and rows[0].ticker == "OGDC"


def _many(start: date, n: int, et: str = "board_meeting_notice", outcome: str | None = None) -> list[ScoredEvent]:
    days = [d for d in DAYS if d >= start][: n * 3: 3]
    return [sev("OGDC", d, et, outcome=outcome) for d in days]


def test_calibration_needs_twenty_cases_and_reports_counts():
    evs = _many(date(2026, 1, 5), 25) + _many(date(2026, 1, 6), 5, "rights_issue")
    rows = event_returns(evs, {"OGDC": series({d: 0.3 for d in DAYS[::2]})}, series({}, 1000.0), CAL, LIMITS, 1.0)
    cal = calibration(rows, date(2026, 12, 31), min_cases=20, draws=300)
    assert cal.entries["board_meeting_notice"].status == "ok" and cal.entries["board_meeting_notice"].n_cases == 25
    assert cal.entries["rights_issue"].status == "not enough history" and cal.entries["rights_issue"].n_cases == 5
    em = expected_move(cal, "rights_issue", None)
    assert em.by_horizon is None and em.n_cases == 5 and em.status == "not enough history"
    h = cal.entries["board_meeting_notice"].horizons[1]
    assert h.ci90_low_pct <= h.mean_pct <= h.ci90_high_pct


def test_bucket_falls_back_to_the_event_type_when_it_has_too_few_cases():
    evs = _many(date(2026, 1, 5), 22, "results") + [sev("HBL", date(2026, 2, 2), "results", outcome="beat")]
    rows = event_returns(evs, {"OGDC": series({}), "HBL": series({})}, series({}, 1000.0), CAL, LIMITS, 1.0)
    cal = calibration(rows, date(2026, 12, 31), draws=200)
    em = expected_move(cal, "results", "results:beat")
    assert em.basis == "results" and em.status == "ok" and cal.entries["results:beat"].status == "not enough history"


def test_llm_typed_events_never_enter_the_calibration():
    evs = [sev("OGDC", d, classified_by="llm") for d in DAYS[:60:2]]
    rows = event_returns(evs, {"OGDC": series({})}, series({}, 1000.0), CAL, LIMITS, 1.0)
    assert calibration(rows, date(2026, 12, 31)).events_considered == 0


def test_look_ahead_guard_later_events_and_later_prices_never_change_calibration():
    """The most important test of this prompt: calibration(as_of) depends only on events whose window ended by as_of."""
    as_of = date(2026, 6, 30)
    early = _many(date(2026, 1, 5), 40)                               # windows end long before as_of
    straddle = [sev("OGDC", date(2026, 6, 26), n=7)]                   # window ends 2026-07-03, after as_of: must be ignored
    moves = {d: (0.8 if d.day % 3 == 0 else -0.4) for d in DAYS}
    stock, index = series(moves), series({d: 0.1 for d in DAYS}, 1000.0)
    base = calibration(event_returns(early + straddle, {"OGDC": stock}, index, CAL, LIMITS, 1.0), as_of, draws=500)

    later = _many(date(2026, 7, 1), 30) + [sev("HBL", date(2026, 8, 3), "results", outcome="beat")]
    wild = {d: (9.0 if d > as_of else m) for d, m in moves.items()}   # every price after as_of altered
    changed = calibration(event_returns(early + straddle + later, {"OGDC": series(wild), "HBL": series(wild)}, index, CAL, LIMITS, 1.0),
                          as_of, draws=500)
    assert changed.model_dump() == base.model_dump()
    assert base.events_considered == 40                               # the straddling event is not counted
    # and the guard is not vacuous: a later as_of does see the later events
    assert calibration(event_returns(early + later, {"OGDC": stock, "HBL": stock}, index, CAL, LIMITS, 1.0), date(2026, 12, 31)).events_considered > 40


def test_bootstrap_is_seeded_and_resamples_event_days():
    import numpy as np
    v, days = np.array([1.0, 1.0, -1.0, 3.0]), np.array([1, 1, 2, 3])
    assert bootstrap_ci(v, days, 500, 7) == bootstrap_ci(v, days, 500, 7)
    lo, hi = bootstrap_ci(v, days, 2000, 7)
    assert -1.0 <= lo <= hi <= 3.0
