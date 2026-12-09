"""Task B2c (D46): the Stability and Preserve stock filters as a percentile rule within the scoring universe. Synthetic data only.

Rule: a stock passes when its percentile on the metric (vol_250 for stability, max_drawdown_1y for preserve; 100 = the lowest of the scored
stocks) is at least 100 x (1 - keep share); keep shares from ADVISOR_FILTER_KEEP_SHARE (1/3, 1/2, 2/3 at conservative, moderate, aggressive).
With n distinct values the stock at ascending position i (0-based) passes exactly when i <= share x (n - 1).
"""

from datetime import date

import numpy as np
import pytest
from pydantic import ValidationError

from app.advisor.goals import (FILTER_METRIC, cutoff_value, filter_universe, goal_filter, keep_share, percentile_lower_better,
                               validate_keep_share)
from app.advisor.scorecard import build_scorebook, percentile_ranks, rank, scorecard
from app.core.config import Settings
from tests.portfolio_helpers import frame, psettings

END = date(2026, 12, 8)
D = END.isoformat()
LEVELS = ("conservative", "moderate", "aggressive")


def known_universe(n: int) -> dict[str, dict[str, float]]:
    """n stocks: volatility rises with the index, drawdown FALLS with it (so the two filters keep different stocks)."""
    return {f"T{i:03d}": {"vol_250": 10.0 + i, "max_drawdown_1y": 5.0 + (n - 1 - i)} for i in range(n)}


def passing(metrics: dict, goal: str, level: str, s: Settings) -> list[str]:
    uni = filter_universe(metrics, D)
    return sorted(t for t, m in metrics.items() if goal_filter(m, D, level, goal, s, uni).passed)


@pytest.fixture
def s():
    return Settings(_env_file=None)


def test_default_keep_shares(s):
    for g in FILTER_METRIC:
        assert [keep_share(g, lv, s) for lv in LEVELS] == pytest.approx([1 / 3, 1 / 2, 2 / 3])
    assert keep_share("stability", "Balanced", s) == pytest.approx(0.5)               # app names map as everywhere else


@pytest.mark.parametrize("n, want", [(30, (10, 15, 20)), (100, (34, 50, 67)), (31, (11, 16, 21))])
def test_each_level_keeps_the_lowest_share_of_a_known_universe(s, n, want):
    m = known_universe(n)
    for lv, k in zip(LEVELS, want):
        stab = passing(m, "stability", lv, s)
        pres = passing(m, "preserve", lv, s)
        assert len(stab) == len(pres) == k
        assert stab == [f"T{i:03d}" for i in range(k)]                                 # the k lowest volatilities
        assert pres == sorted(f"T{i:03d}" for i in range(n - k, n))                   # the k lowest drawdowns


def test_each_goal(s):
    m = known_universe(30)
    uni = filter_universe(m, D)
    for lv in LEVELS:
        for g in ("income", "growth", "balanced"):
            res = [goal_filter(x, D, lv, g, s, uni) for x in m.values()]
            assert all(r.passed for r in res)
            assert all(r.skipped for r in res) if g == "income" else not any(r.skipped for r in res)
        assert len(passing(m, "stability", lv, s)) < 30 and len(passing(m, "preserve", lv, s)) < 30
    # a riskier level never keeps fewer stocks, and keeps every stock a careful level keeps
    for g in FILTER_METRIC:
        c, mo, a = (set(passing(m, g, lv, s)) for lv in LEVELS)
        assert c <= mo <= a


def test_debatable_subset_is_counted_within_the_whole_universe(s):
    """The percentile is within the SCORING universe (30 stocks), never within the debatable subset: 9 debatable stocks among the most
    volatile pass nothing at conservative, although they are 'the lowest third' of themselves."""
    m = known_universe(30)
    uni = filter_universe(m, D)
    debatable = [f"T{i:03d}" for i in range(21, 30)]                                    # the 9 most volatile
    mixed = [f"T{i:03d}" for i in (0, 4, 9, 10, 14, 15, 19, 20, 29)]                     # spread across the universe
    for lv, want_hi, want_mixed in zip(LEVELS, (0, 0, 0), (3, 5, 7)):
        hi = sum(goal_filter(m[t], D, lv, "stability", s, uni).passed for t in debatable)
        mx = sum(goal_filter(m[t], D, lv, "stability", s, uni).passed for t in mixed)
        assert (hi, mx) == (want_hi, want_mixed)
    # preserve ranks drawdowns, which fall with the index here: the 9 "volatile" ones are the calmest by drawdown
    assert sum(goal_filter(m[t], D, "conservative", "preserve", s, uni).passed for t in debatable) == 9


def test_debatable_counted_separately_on_a_scorebook(tmp_path):
    s = psettings(tmp_path)
    fr = {f"K{i:02d}": frame(700 + i, n=400, end=END, start=100, vol=0.006 + 0.001 * i) for i in range(24)}
    book = build_scorebook(fr, END, s, "synthetic")
    by_vol = sorted(book.universe, key=lambda t: book.metrics[t].values["vol_250"])
    debatable = by_vol[::3]                                                               # 8 of the 24, every third by volatility
    for lv, k in zip(LEVELS, (8, 12, 16)):                                                 # i <= 7.67 / 11.5 / 15.33 of 24
        ranking = rank(book, lv, "stability")
        assert set(ranking.passed()) == set(by_vol[:k])
        assert sum(t in set(ranking.passed()) for t in debatable) == len([t for t in debatable if by_vol.index(t) < k])


def test_filter_percentile_matches_the_scorebook(tmp_path):
    s = psettings(tmp_path)
    fr = {f"K{i:02d}": frame(800 + i, n=400, end=END, start=100, vol=0.006 + 0.0007 * i) for i in range(15)}
    book = build_scorebook(fr, END, s, "synthetic")
    for t in book.universe:
        for g, m in FILTER_METRIC.items():
            p = percentile_lower_better(book.metrics[t].values[m], book.filter_universe.values[m])
            assert p == pytest.approx(book.percentiles[t][m])
        card = scorecard(book, t, "moderate", "stability")
        assert f"percentile {book.percentiles[t]['vol_250']:.1f} of the 15 scored stocks" in card.filter.reason


def test_ties_at_the_edge_count_half(s):
    vals = {f"T{i}": {"vol_250": v, "max_drawdown_1y": 1.0} for i, v in enumerate([10, 11, 12, 12, 13, 14, 15])}
    uni = filter_universe(vals, D)
    assert percentile_lower_better(12.0, uni.values["vol_250"]) == pytest.approx(100 * (3 + 0.5) / 6)
    # every stock has the same drawdown: each sits at percentile 50, so moderate (needs >= 50) keeps all, conservative none
    assert len(passing(vals, "preserve", "moderate", s)) == 7 and passing(vals, "preserve", "conservative", s) == []


def test_percentile_formula_is_the_scorecards():
    rng = np.random.default_rng(3)
    x = {f"T{i}": float(v) for i, v in enumerate(np.round(rng.normal(30, 8, 40), 1))}      # with ties
    ref = percentile_ranks(x, higher_is_better=False)
    vals = tuple(sorted(x.values()))
    assert all(percentile_lower_better(v, vals) == pytest.approx(ref[t]) for t, v in x.items())
    assert percentile_lower_better(5.0, (5.0,)) == 50.0


def test_cutoff_value_and_reason_name_the_share(s):
    m = known_universe(31)
    uni = filter_universe(m, D)
    assert cutoff_value(uni.values["vol_250"], 1 / 3) == pytest.approx(20.0)              # position 10 of 0..30
    r = goal_filter(m["T010"], D, "conservative", "stability", s, uni)
    assert r.passed and "lowest third" in r.reason and "about 20.00 % a year or less" in r.reason
    assert not goal_filter(m["T011"], D, "conservative", "stability", s, uni).passed


def test_keep_share_is_a_validated_setting():
    tight = {"stability": {"conservative": 0.1, "moderate": 0.2, "aggressive": 0.3},
             "preserve": {"conservative": 0.5, "moderate": 0.5, "aggressive": 1.0}}
    s = Settings(_env_file=None, advisor_filter_keep_share=tight)
    m = known_universe(30)
    assert len(passing(m, "stability", "conservative", s)) == 3 and len(passing(m, "preserve", "aggressive", s)) == 30
    for bad in ({"stability": tight["stability"]},                                             # a goal missing
                {**tight, "stability": {"conservative": 0.5, "moderate": 0.4, "aggressive": 0.6}},   # not monotone
                {**tight, "preserve": {"conservative": 0.0, "moderate": 0.5, "aggressive": 0.6}},    # zero
                {**tight, "preserve": {"conservative": 0.3, "moderate": 0.5}}):                      # a level missing
        with pytest.raises((ValidationError, ValueError)):
            Settings(_env_file=None, advisor_filter_keep_share=bad)
    assert validate_keep_share(tight)["preserve"]["aggressive"] == 1.0


def test_the_filters_no_longer_depend_on_the_portfolio_bands():
    m = known_universe(30)
    a = Settings(_env_file=None)
    b = Settings(_env_file=None, advisor_risk_bands={lv: {"vol_low": 1.0, "vol_high": 2.0, "drawdown_low": 1.0, "drawdown_high": 2.0} for lv in LEVELS})
    for g in FILTER_METRIC:
        for lv in LEVELS:
            assert passing(m, g, lv, a) == passing(m, g, lv, b)
