"""Advisor build plan B2: the scorecard (metrics, percentiles, renormalisation, items, determinism, as_of slicing, goal ordering, speed).
Synthetic price fixtures only; no network, no model, no database."""

import math
import statistics
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import app.advisor.scorecard as sc
from app.advisor.data import AdvisorData
from app.advisor.goals import NOT_SCORED_REASONS
from app.advisor.scorecard import (METRICS, build_scorebook, compute_metrics, family_scores, overall_score, percentile_ranks, rank, scorecard,
                                   score_id)
from app.portfolio.market import MarketData
from tests.portfolio_helpers import frame, psettings

END = date(2026, 12, 8)


@pytest.fixture
def s(tmp_path):
    return psettings(tmp_path)


def series_frame(closes, end: date = END, volumes=None) -> pd.DataFrame:
    """A frame from a list of closes on consecutive business days ending at `end` (open = high = low = close)."""
    n = len(closes)
    days = list(pd.bdate_range(end=end, periods=n).date)
    vol = volumes if volumes is not None else [1000.0] * n
    c = [float(x) for x in closes]
    return pd.DataFrame({"date": days, "open": c, "high": c, "low": c, "close": c, "volume": [float(v) for v in vol]})


def universe(n=12, rows=800, end=END) -> dict[str, pd.DataFrame]:
    return {f"T{i:02d}": frame(i + 1, n=rows, end=end, start=80 + 10 * i, vol=0.008 + 0.002 * (i % 6), volume=800_000 + 50_000 * i)
            for i in range(n)}


# --- each metric against a hand-computed small series --------------------------------------------------------------------------------------
def pattern(n=260):
    """Deterministic closes moving within +-9 % (inside the 10 % price limit), with a dip in the last year."""
    out, c = [], 100.0
    moves = [0.012, -0.008, 0.005, -0.015, 0.02, -0.004, 0.009, -0.011]
    for k in range(n):
        c *= 1 + moves[k % len(moves)]
        if k == n - 40:
            c *= 0.89                        # with that day's +2 %: one -9.2 % day ("at the limit": >= 0.9 x 10 %, inside 10 % + 1 % tolerance)
        out.append(round(c, 4))
    return out


def test_volatility_downside_var_cvar_against_hand_computation(s):
    closes = pattern()
    m = compute_metrics(series_frame(closes), "HAND", END, s)
    r = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    for n, name in ((20, "vol_20"), (60, "vol_60"), (250, "vol_250")):
        assert m.values[name] == pytest.approx(statistics.stdev(r[-n:]) * math.sqrt(250) * 100, rel=1e-9)
    w = r[-250:]
    assert m.values["downside_dev_250"] == pytest.approx(math.sqrt(sum(min(x, 0) ** 2 for x in w) / 250) * math.sqrt(250) * 100, rel=1e-9)
    srt = sorted(w)
    pos = 0.05 * (len(srt) - 1)                       # linear interpolation between order statistics
    lo = int(math.floor(pos))
    q = srt[lo] + (srt[lo + 1] - srt[lo]) * (pos - lo)
    assert m.values["var_95"] == pytest.approx(-q * 100, rel=1e-9)
    assert m.values["cvar_95"] == pytest.approx(-statistics.mean([x for x in w if x <= q]) * 100, rel=1e-9)


def test_drawdown_returns_moving_averages_against_hand_computation(s):
    closes = pattern()
    m = compute_metrics(series_frame(closes), "HAND", END, s)
    last = closes[-251:]
    peak, worst = last[0], 0.0
    for c in last:
        peak = max(peak, c)
        worst = max(worst, 1 - c / peak)
    assert m.values["max_drawdown_1y"] == pytest.approx(worst * 100, rel=1e-9)
    assert m.values["max_drawdown_3y"] is None                       # 260 rows: under 3 years
    for n, name in ((21, "ret_1m"), (63, "ret_3m"), (126, "ret_6m"), (250, "ret_12m")):
        assert m.values[name] == pytest.approx((closes[-1] / closes[-1 - n] - 1) * 100, rel=1e-9)
    assert m.values["mom_12_1"] == pytest.approx((closes[-22] / closes[-251] - 1) * 100, rel=1e-9)
    assert m.values["px_vs_sma50"] == pytest.approx((closes[-1] / statistics.mean(closes[-50:]) - 1) * 100, rel=1e-9)
    assert m.values["px_vs_sma200"] == pytest.approx((closes[-1] / statistics.mean(closes[-200:]) - 1) * 100, rel=1e-9)


def test_liquidity_metrics_against_hand_computation(s):
    closes = pattern()
    vols = [1000.0 + 10 * (k % 7) for k in range(len(closes))]
    vols[-5] = 100.0                                      # one low-volume day (< 0.2 x median)
    vols[-3] = 0.0                                        # a row with no trade (halt flag)
    vols[-1] = 0.0                                        # and the last row: the last trade was the day before
    f = series_frame(closes, volumes=vols)
    m = compute_metrics(f, "HAND", END, s)
    assert m.values["median_value_20"] == pytest.approx(statistics.median([c * v for c, v in zip(closes[-20:], vols[-20:])]))
    med = statistics.median(vols[-250:])
    low = sum(1 for v in vols[-250:] if v == 0 or v < 0.2 * med)
    assert low == 3 and m.values["low_volume_share"] == pytest.approx(low / 250 * 100)
    r = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    assert m.values["limit_days_250"] == sum(1 for x in r[-250:] if abs(x) * 100 >= 9.0) == 1
    assert m.values["days_since_last_trade"] == (END - f["date"].iloc[-2]).days
    codes = {fl["code"] for fl in m.flags}
    assert {"halts", "history_short"} <= codes


def test_too_short_history_leaves_metrics_missing_never_zero(s):
    m = compute_metrics(series_frame([100 + k for k in range(15)]), "TINY", END, s)
    assert m.values["vol_20"] is None and m.values["ret_1m"] is None and m.values["median_value_20"] is None
    assert m.values["days_since_last_trade"] == 0
    assert any(f["code"] == "history_short" for f in m.flags)


# --- corporate actions and data-quality flags ----------------------------------------------------------------------------------------------
def test_matched_split_counts_only_its_residual_move(s):
    closes = [100.0] * 200 + [100.5 / 2] + [50.25] * 60           # a 2-for-1 split with a +0.5 % residual move
    vols = [1000.0] * 200 + [2000.0] * 61
    m = compute_metrics(series_frame(closes, volumes=vols), "SPLT", END, s)
    assert m.values["max_drawdown_1y"] == pytest.approx(0.0)      # not a -50 % drawdown
    assert m.values["ret_12m"] == pytest.approx(0.5, rel=1e-6)    # only the residual move
    assert m.values["low_volume_share"] == 0.0                    # earlier volume scaled by the factor
    flag = next(f for f in m.flags if f["code"] == "corporate_action_breaks")
    assert "1 adjusted by an inferred factor" in flag["detail"]


def test_unexplained_break_is_left_out_and_flagged(s):
    closes = [100.0] * 200 + [131.0] * 61                         # +31 % in a day: beyond the limit, no clean ratio (upward)
    m = compute_metrics(series_frame(closes), "JUMP", END, s)
    assert m.values["ret_12m"] == pytest.approx(0.0)
    assert m.values["vol_250"] == pytest.approx(0.0)
    flag = next(f for f in m.flags if f["code"] == "corporate_action_breaks")
    assert "1 left out" in flag["detail"]


def test_stale_price_and_gaps_are_flagged(s):
    f = series_frame(pattern())
    n = len(f)
    f["date"] = [d if k < n - 30 else d + timedelta(days=14) for k, d in enumerate(f["date"])]      # one gap of 15+ calendar days
    as_of = f["date"].iloc[-1] + timedelta(days=10)                                                  # no price in the last 10 days
    m = compute_metrics(f, "OLD", as_of, s)
    codes = {fl["code"]: fl["detail"] for fl in m.flags}
    assert "stale_price" in codes and "10 calendar days" in codes["stale_price"]
    assert "gaps" in codes and "1 gap(s)" in codes["gaps"]
    assert m.values["days_since_last_trade"] == 10


# --- percentiles, families, renormalisation -----------------------------------------------------------------------------------------------
def test_percentiles_by_hand():
    up = percentile_ranks({"A": 1.0, "B": 2.0, "C": 2.0, "D": 4.0, "E": None}, higher_is_better=True)
    assert up == {"A": 0.0, "B": 50.0, "C": 50.0, "D": 100.0}
    down = percentile_ranks({"A": 1.0, "B": 2.0, "C": 2.0, "D": 4.0}, higher_is_better=False)
    assert down == {"A": 100.0, "B": 50.0, "C": 50.0, "D": 0.0}
    assert percentile_ranks({"A": 3.0}, True) == {"A": 50.0} and percentile_ranks({}, True) == {}


def test_family_score_is_the_mean_of_its_metric_percentiles():
    pcts = {"vol_20": 10.0, "vol_60": 30.0, "median_value_20": 80.0}
    fams, missing = family_scores(pcts)
    assert fams == {"risk": 20.0, "liquidity": 80.0} and "trend" in missing


def test_weights_renormalised_over_available_families_never_zero_filled(s):
    fams = {"risk": 40.0, "liquidity": 70.0, "trend": 90.0}
    score, used = overall_score(fams, "growth", s)                 # trend 30, quality 30, value 15, risk 15, liquidity 10
    assert used == pytest.approx({"trend": 30 / 55, "risk": 15 / 55, "liquidity": 10 / 55})
    assert score == pytest.approx((30 * 90 + 15 * 40 + 10 * 70) / 55)
    only_liq, used2 = overall_score({"liquidity": 70.0}, "growth", s)
    assert only_liq == pytest.approx(70.0) and used2 == {"liquidity": 1.0}
    assert overall_score({"trend": 50.0}, "income", s) == (None, {})   # income uses no trend: no score rather than a zero


def test_scorecard_lists_not_scored_families_with_reasons(s):
    book = build_scorebook(universe(), END, s, "synthetic")
    card = scorecard(book, "T03", "Balanced", "income")
    fams = {d["family"]: d for d in card.not_scored}
    assert set(fams) == set(NOT_SCORED_REASONS)
    assert fams["income"]["goal_weight"] == 40 and "dividend" in fams["income"]["reason"]
    assert card.weights_used == pytest.approx({"risk": 20 / 35, "liquidity": 15 / 35})
    assert "dividend record" in card.filter.skipped[0]


def test_a_stock_missing_a_family_is_renormalised_for_itself(tmp_path):
    s = psettings(tmp_path, scoring_min_days=15)
    fr = universe(6)
    fr["NEW"] = frame(77, n=15, end=END)
    book = build_scorebook(fr, END, s, "synthetic")
    card = scorecard(book, "NEW", "moderate", "growth")
    assert set(card.families) == {"liquidity"} and card.weights_used == {"liquidity": 1.0}
    reasons = {d["family"]: d["reason"] for d in card.not_scored}
    assert "history too short" in reasons["trend"] and "history too short" in reasons["risk"]
    assert card.overall == pytest.approx(card.families["liquidity"])


# --- the scorebook --------------------------------------------------------------------------------------------------------------------------
def test_determinism_same_inputs_same_book(s):
    a = build_scorebook(universe(), END, s, "synthetic")
    shuffled = dict(reversed(list(universe().items())))
    b = build_scorebook(shuffled, END, s, "synthetic")
    assert a.universe == b.universe and a.percentiles == b.percentiles and a.families == b.families
    assert a.items == b.items and a.proxy.groups == b.proxy.groups
    ra, rb = rank(a, "moderate", "growth"), rank(b, "moderate", "growth")
    assert ra.entries == rb.entries


def test_as_of_slicing_later_rows_change_nothing(s):
    early = END - timedelta(days=60)
    full = universe()
    cut = {t: f[f["date"] <= early].copy() for t, f in full.items()}
    wild = {t: f.assign(close=np.where(f["date"] > early, f["close"] * 3, f["close"]),
                        volume=np.where(f["date"] > early, 1.0, f["volume"])) for t, f in full.items()}
    a = build_scorebook(cut, early, s, "synthetic")
    b = build_scorebook(wild, early, s, "synthetic")
    assert a.items == b.items and a.percentiles == b.percentiles and a.proxy.groups == b.proxy.groups
    assert all(m.last_date <= early for m in b.metrics.values())
    assert all(i.date == early for i in b.items.values())


def test_scoring_universe_and_excluded(tmp_path):
    s = psettings(tmp_path)
    fr = universe(5)
    fr["SHORT"] = frame(55, n=100, end=END)
    book = build_scorebook(fr, END, s, "synthetic")
    assert "SHORT" not in book.universe and "100 trading days" in book.excluded["SHORT"]
    with pytest.raises(KeyError, match="not scored"):
        scorecard(book, "SHORT", "moderate", "balanced")


def test_scorecard_item_is_dated_sourced_and_cites_its_numbers(s):
    book = build_scorebook(universe(), END, s, "evidence.prices to 2026-12-08")
    it = book.items["T05"]
    assert it.id == "T05-SCORE-2026-12-08" == score_id("t05", END)
    assert it.ticker == "T05" and it.date == END and it.kind == "indicator"
    assert it.source == "computed from evidence.prices to 2026-12-08"
    assert "as of 2026-12-08" in it.text and "not a return forecast" in it.text and "not a sector" in it.text
    assert it.details["price_source"] == "evidence.prices to 2026-12-08" and it.details["as_of"] == "2026-12-08"
    for g in ("preserve", "income", "growth", "stability", "balanced"):
        assert f"score_{g}" in it.values
    vol = it.values["vol_250"]
    assert f"{vol:.2f}" in it.text                                  # the number in the text is the stored one
    assert it.values["pct_vol_250"] == pytest.approx(book.percentiles["T05"]["vol_250"], abs=0.01)


def test_changing_goal_or_risk_recomputes_nothing(s, monkeypatch):
    book = build_scorebook(universe(), END, s, "synthetic")
    calls = []
    for name in ("compute_metrics", "percentile_ranks", "correlation_groups", "family_scores"):
        monkeypatch.setattr(sc, name, lambda *a, _n=name, **k: calls.append(_n))
    for level in ("Conservative", "Balanced", "Growth"):
        for g in ("preserve", "income", "growth", "stability", "balanced"):
            rank(book, level, g)
            scorecard(book, "T01", level, g)
    assert calls == []


def test_advisor_data_keeps_one_book_per_as_of(s):
    data = AdvisorData(MarketData(universe(6), "synthetic", s), [], s)
    a = data.scorebook(END)
    assert data.scorebook(END) is a and data.scorebook(END - timedelta(days=7)) is not a
    assert a.price_source == "synthetic"


# --- goals over the book -------------------------------------------------------------------------------------------------------------------
def test_preserve_ranks_a_low_volatility_stock_above_a_high_volatility_one_of_equal_liquidity(s):
    fr = universe(8)
    for name, vol, seed in (("CALM", 0.006, 501), ("WILD", 0.03, 502)):
        f = frame(seed, n=800, end=END, start=100, vol=vol)
        f["volume"] = 50_000_000 / f["close"]                       # the same traded value every day
        fr[name] = f
    book = build_scorebook(fr, END, s, "synthetic")
    assert book.metrics["CALM"].values["median_value_20"] == pytest.approx(book.metrics["WILD"].values["median_value_20"])
    calm, wild = scorecard(book, "CALM", "moderate", "preserve"), scorecard(book, "WILD", "moderate", "preserve")
    assert calm.overall > wild.overall
    order = [e.ticker for e in rank(book, "moderate", "preserve").entries]
    assert order.index("CALM") < order.index("WILD")


def test_goal_filters_exclude_with_reasons(s):
    fr = universe(6)
    fr["WILD"] = frame(502, n=800, end=END, start=100, vol=0.035)
    book = build_scorebook(fr, END, s, "synthetic")
    stab = rank(book, "Conservative", "stability")
    wild = next(e for e in stab.entries if e.ticker == "WILD")
    assert not wild.passed and "percentile 0.0 of the 7 scored stocks" in wild.reason and "lowest third" in wild.reason
    assert "2026-12-08" in wild.reason and "excluded" in wild.reason
    assert stab.entries[-1].passed is False or all(e.passed for e in stab.entries)       # excluded ones come last
    pres = next(e for e in rank(book, "Conservative", "preserve").entries if e.ticker == "WILD")
    assert not pres.passed and "drawdown" in pres.reason
    assert rank(book, "Growth", "income").skipped_filters and all(e.passed for e in rank(book, "Growth", "income").entries)


def test_hundred_stock_scorebook_is_fast(s):
    fr = {f"K{i:03d}": frame(3000 + i, n=800, end=END, start=50 + i, vol=0.008 + 0.0002 * i, volume=400_000 + 5_000 * i) for i in range(100)}
    t0 = time.perf_counter()
    book = build_scorebook(fr, END, s, "synthetic")
    for g in ("preserve", "income", "growth", "stability", "balanced"):
        rank(book, "moderate", g)
    took = time.perf_counter() - t0
    assert len(book.universe) == 100 and len(book.items) == 100
    assert took < 5.0, f"100-stock scorebook took {took:.2f} s"


# --- isolation from the debate ---------------------------------------------------------------------------------------------------------------
def test_advisor_scoring_modules_do_not_touch_debates_or_models():
    root = Path(sc.__file__).parent
    for name in ("scorecard.py", "goals.py", "riskband.py", "sector_proxy.py"):
        src = (root / name).read_text(encoding="utf-8")
        for banned in ("app.agents", "app.faithfulness", "app.llm", "app.portfolio.debates", "app.evidence.store"):
            assert banned not in src, f"{name} imports {banned}"


def test_metrics_table_is_complete():
    assert {m.family for m in METRICS} == {"risk", "liquidity", "trend"}
    assert len({m.name for m in METRICS}) == len(METRICS) == 19
