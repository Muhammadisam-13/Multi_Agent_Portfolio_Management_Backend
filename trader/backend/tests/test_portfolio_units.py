"""Prompt 8 unit tests: questionnaire scoring and mapping, fees and sizing by hand, lot rounding, the caps, the path walker, path statistics, the
base-rate reproduction and the bootstrap."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app.core.config import Settings
from app.data.quant.baserate import baserate_items
from app.data.quant.indicators import IndicatorParams
from app.portfolio.fees import fees, round_trip_pct, side_pct
from app.portfolio.market import Bar
from app.portfolio.paths import baserate_distribution, path_stats, stop_distance_pct, walk
from app.portfolio.risk import LEVELS, QUESTION_IDS, QUESTIONS, params_for, score
from app.portfolio.simulate import draw_paths, simulate
from app.portfolio.sizing import round_down_to_lot, size_buy, trim_to_cap

S = Settings(_env_file=None)


def answers(v: int, **over) -> dict:
    a = {q: v for q in QUESTION_IDS}
    a.update(over)
    return a


# --- questionnaire ---------------------------------------------------------------------

def test_there_are_eight_questions_with_four_options():
    assert len(QUESTIONS) == 8 and all(len(q.options) == 4 for q in QUESTIONS)
    assert set(QUESTION_IDS) == {"loss_tolerance", "time_horizon", "experience", "reaction_to_fall", "income_stability", "share_of_savings", "goal",
                                 "target_realism"}


@pytest.mark.parametrize("total_answers,level", [(answers(1, loss_tolerance=1, experience=2), "conservative"),   # 9
                                                 (answers(1, loss_tolerance=2, experience=2), "moderate"),         # 10
                                                 (answers(2), "moderate"),                                          # 16
                                                 (answers(2, goal=3), "aggressive"),                                # 17
                                                 (answers(3), "aggressive")])                                       # 24
def test_cut_offs(total_answers, level):
    sc = score(total_answers)
    assert sc.level == level == sc.level_by_total and sc.total == sum(total_answers.values())


def test_no_loss_tolerance_forces_conservative_and_sell_everything_caps_at_moderate():
    sc = score(answers(3, loss_tolerance=0))
    assert sc.total == 21 and sc.level_by_total == "aggressive" and sc.level == "conservative" and sc.rules_applied
    sc = score(answers(3, reaction_to_fall=0))
    assert sc.level_by_total == "aggressive" and sc.level == "moderate"


def test_unrealistic_target_warns_and_does_not_raise_the_level():
    hi = score(answers(2, target_realism=0))
    lo = score(answers(2, target_realism=3))
    assert hi.total < lo.total and any("2 %" in w for w in hi.warnings) and not any("2 %" in w for w in lo.warnings)


def test_experience_and_params_follow_the_level():
    assert score(answers(1, experience=0)).experience_level == "beginner"
    assert score(answers(1, experience=2)).experience_level == "intermediate"
    assert score(answers(3)).experience_level == "expert"
    c, m, a = (params_for(x) for x in ("conservative", "moderate", "aggressive"))
    assert c.max_weight < m.max_weight < a.max_weight and c.cash_reserve > m.cash_reserve > a.cash_reserve
    assert c.stop_atr_mult < m.stop_atr_mult < a.stop_atr_mult and c.max_correlation < m.max_correlation < a.max_correlation
    assert c.min_liquidity_pkr > m.min_liquidity_pkr > a.min_liquidity_pkr and set(LEVELS) == {"conservative", "moderate", "aggressive"}


@pytest.mark.parametrize("bad", [{"loss_tolerance": 1}, answers(1, goal=4), {**answers(1), "extra": 1}, answers(1, goal=-1)])
def test_bad_answers_are_refused(bad):
    with pytest.raises(ValueError):
        score(bad)


# --- fees --------------------------------------------------------------------------------

def test_fees_by_hand():
    f = fees("buy", 1000, 300.0, S)                    # value 300,000
    assert f.value_pkr == 300000 and f.commission_pkr == 450.0           # 0.15 % (0.03 x 1000 = 30 is lower)
    assert f.sales_tax_pkr == 67.5 and f.exchange_clearing_pkr == 60.0 and f.cvt_pkr == 60.0 and f.total_pkr == 637.5
    s = fees("sell", 1000, 300.0, S)
    assert s.cvt_pkr == 0 and s.total_pkr == 577.5
    cheap = fees("buy", 1000, 10.0, S)                 # 0.15 % of 10,000 = 15 < 0.03 x 1000 = 30: the minimum applies
    assert cheap.commission_pkr == 30.0
    assert side_pct("buy", 300, S) == pytest.approx(0.2125) and side_pct("sell", 300, S) == pytest.approx(0.1925)
    assert round_trip_pct(300, S) == pytest.approx(0.405)
    assert fees("buy", 0, 300, S).total_pkr == 0
    with pytest.raises(ValueError):
        fees("short", 1, 1, S)


# --- sizing --------------------------------------------------------------------------------

M = params_for("moderate")


def size(**kw):
    base = dict(price=100.0, stop_distance=4.0, capital=1_000_000, equity=1_000_000, cash=1_000_000, risk=M, max_loss_per_trade_pct=1.0,
                daily_risk_left_pkr=20_000, held_value=0.0, sector_value=0.0, correlated=[], median_value_20=1_000_000_000, liquidity_max_share=0.05,
                buy_fee_pct=0.2125, lot=1)
    base.update(kw)
    return size_buy(**base)


def test_sizing_by_hand_risk_then_weight():
    r = size()                                         # risk 10,000 / 4 = 2,500 shares = 250,000 PKR > 15 % of 1,000,000 = 1,500 shares
    assert r.caps["risk_per_trade"] == 2500 and r.caps["weight"] == 1500 and r.shares == 1500 and r.binding == "weight"
    assert r.risk_amount_pkr == 10000 and r.planned_loss_at_stop_pkr == 6000
    r = size(stop_distance=10.0)                       # 10,000 / 10 = 1,000 shares < 1,500
    assert r.shares == 1000 and r.binding == "risk_per_trade"


def test_lot_rounding_is_down():
    assert round_down_to_lot(1499.9, 1) == 1499 and round_down_to_lot(1499, 100) == 1400 and round_down_to_lot(99, 100) == 0
    assert round_down_to_lot(-5, 1) == 0
    r = size(stop_distance=10.0, lot=300)
    assert r.shares == 900
    r = size(stop_distance=10.0, lot=5000)
    assert r.shares == 0 and any("less than one lot" in n for n in r.notes)


def test_liquidity_cash_daily_and_sector_caps():
    r = size(median_value_20=2_000_000)                # 5 % of 2,000,000 = 100,000 PKR = 1,000 shares
    assert r.binding == "liquidity" and r.shares == 1000
    r = size(cash=150_000)                             # (150,000 - 10 % x 1,000,000) / (100 x 1.002125) = 498.9
    assert r.binding == "cash" and r.shares == 498
    r = size(daily_risk_left_pkr=2_000)                # 2,000 / 4 = 500
    assert r.binding == "daily_loss" and r.shares == 500
    r = size(sector_value=300_000)                     # (35 % x 1,000,000 - 300,000) / 100 = 500
    assert r.binding == "sector" and r.shares == 500


def test_holdings_count_toward_the_caps():
    r = size(held_value=100_000)                       # (150,000 - 100,000) / 100 = 500
    assert r.binding == "weight" and r.shares == 500
    r = size(held_value=200_000)
    assert r.shares == 0


def test_correlation_cap_limits_the_pair():
    r = size(correlated=[("MCB", 0.85, 150_000)])      # pair cap 22.5 % = 225,000 - 150,000 = 75,000 PKR = 750 shares
    assert r.binding == "correlation" and r.shares == 750 and "MCB" in r.notes[0]
    r = size(correlated=[("MCB", 0.85, 50_000), ("UBL", 0.9, 200_000)])
    assert r.caps["correlation"] == 250 and r.shares == 250


def test_trim_to_cap():
    assert trim_to_cap(quantity=1000, price=200, equity=1_000_000, risk=M, lot=1) == 250          # 200,000 - 150,000 = 50,000 PKR
    assert trim_to_cap(quantity=1000, price=100, equity=1_000_000, risk=M, lot=1) == 0
    assert trim_to_cap(quantity=1000, price=200, equity=1_000_000, risk=M, lot=100) == 300         # rounded up so the cap holds


def test_stop_distance_capped_at_the_daily_limit():
    assert stop_distance_pct(2.0, 2.0, 10.0) == 4.0 and stop_distance_pct(6.0, 2.0, 10.0) == 10.0


# --- the walker ----------------------------------------------------------------------------

D0 = date(2026, 1, 5)


def bars(*ohlc) -> list[Bar]:
    return [Bar(D0 + timedelta(days=i), *x) for i, x in enumerate(ohlc)]


def test_walk_target_first_stop_first_and_horizon():
    r = walk(bars((100, 101, 99.5, 100.5), (100.5, 103, 100, 102.5)), stop=97, target=102)
    assert r.exit_reason == "target" and r.exit_price == 102 and r.exit_date == D0 + timedelta(days=1) and r.reached_target
    r = walk(bars((100, 101, 96.5, 98), (98, 103, 97, 102.5)), stop=97, target=102)
    assert r.exit_reason == "stop" and r.exit_price == 97 and r.bars_held == 1 and r.stopped
    r = walk(bars((100, 101, 99, 100.5), (100.5, 101.5, 99.5, 101)), stop=97, target=102)
    assert r.exit_reason == "horizon" and r.exit_price == 101 and r.gross_return_pct == pytest.approx(1.0)
    assert r.max_adverse_pct == pytest.approx(-1.0) and r.max_favourable_pct == pytest.approx(1.5)


def test_walk_same_day_tie_is_the_stop():
    r = walk(bars((100, 103, 96, 101)), stop=97, target=102)
    assert r.exit_reason == "stop" and r.exit_price == 97


def test_walk_gaps_exit_at_the_open():
    r = walk(bars((100, 101, 99, 100), (95, 96, 94, 95.5)), stop=97, target=102)
    assert r.exit_reason == "stop_at_open" and r.exit_price == 95 and r.gross_return_pct == pytest.approx(-5.0)
    r = walk(bars((100, 101, 99, 100), (104, 105, 103, 104)), stop=97, target=102)
    assert r.exit_reason == "target_at_open" and r.exit_price == 104
    r = walk(bars((96, 98, 95, 97)), stop=97, target=102, entry_price=96.0)      # the entry open is already below the stop
    assert r.exit_reason == "stop_at_open"


def test_walk_without_exit_at_end_and_continuing_a_position():
    r = walk(bars((100, 101, 99, 100.5)), stop=97, target=102, exit_at_end=False)
    assert r.exit_reason == "open" and r.exit_price is None and r.gross_return_pct is None
    r = walk(bars((95, 96, 94, 95)), stop=97, target=102, entry_price=100.0, first_is_entry=False)
    assert r.exit_reason == "stop_at_open" and r.entry_price == 100.0


def ohlc_frame(closes, spread=0.01):
    days = list(pd.bdate_range("2025-01-01", periods=len(closes)).date)
    c = np.array(closes, dtype=float)
    o = np.concatenate([[c[0]], c[:-1]])
    return pd.DataFrame({"date": days, "open": o, "high": np.maximum(o, c) * (1 + spread), "low": np.minimum(o, c) * (1 - spread), "close": c,
                         "volume": 1e6})


def test_path_stats_on_a_rising_path_reach_the_target_and_count_fees():
    df = ohlc_frame([100 * 1.01 ** i for i in range(60)])
    ps = path_stats(df, pd.Series([2.0] * 60), [], 2, 40, 2.0, 10.0, target_gross_pct=0.9, round_trip_fee_pct=0.4)
    assert ps.n_paths == 38 and ps.share_target_first == 1.0            # 40 rows, horizon 2: windows j = lo .. last - 2 and ps.share_stop_first == 0.0
    assert ps.mean_net_return_pct == pytest.approx(0.5, abs=1e-9)                # out at the target (+0.9 %) minus 0.4 % fees


def test_path_stats_on_a_falling_path_hit_the_stop_and_skip_breaks_and_missing_atr():
    df = ohlc_frame([100 * 0.97 ** i for i in range(60)])
    atr = pd.Series([1.0] * 60)
    atr.iloc[50] = np.nan
    ps = path_stats(df, atr, [55], 2, 40, 2.0, 10.0, 0.9, 0.4)                    # stop 2 % below the open; each day falls 3 %
    assert ps.share_stop_first == 1.0 and ps.skipped_reasons == {"break": 2, "no_atr": 1} and ps.n_paths == 38 - 3


def test_the_distribution_reproduces_the_baserate_item():
    rng = np.random.default_rng(7)
    closes = 100 * np.cumprod(1 + rng.normal(0, 0.015, 320))
    df = ohlc_frame(list(closes))
    items = {i.id: i for i in baserate_items("OGDC", df, "psx_dps", None, None, None, IndicatorParams())}
    last = df["date"].iloc[-1]
    for h in (1, 2, 5):
        v = items[f"OGDC-BASERATE-{last}-H{h}"].values
        d = baserate_distribution(df, [], h, 250)
        assert d.n_windows == v["n_windows"] and d.n_left_out == v["n_left_out"]
        assert (round(d.p10_pct, 4), round(d.p50_pct, 4), round(d.p90_pct, 4)) == (v["p10_pct"], v["p50_pct"], v["p90_pct"])
        assert round(d.share_up * 100, 4) == v["share_up_pct"]


# --- the bootstrap ------------------------------------------------------------------------

def joint(n=250, seed=3):
    rng = np.random.default_rng(seed)
    idx = list(pd.bdate_range("2025-01-01", periods=n).date)
    return pd.DataFrame({"AAA": rng.normal(0.001, 0.01, n), "BBB": rng.normal(0, 0.02, n)}, index=idx)


def sim(r, **kw):
    base = dict(draws=2000, block=5, seed=11, fees_now_pkr=0.0, exit_fee_pct={}, target_pct=0.5, max_loss_per_day_pct=2.0)
    base.update(kw)
    return simulate(r, {"BBB": 50_000, "AAA": 100_000}, 1_000_000, 1_000_000, 2, **base)


def test_bootstrap_is_deterministic_with_the_seed_and_changes_with_another():
    r = joint()
    a, b, c = sim(r), sim(r), sim(r, seed=12)
    assert a == b and a != c
    assert (a.n_draws, a.n_rows, a.n_distinct_windows, a.n_non_overlapping, a.block_days) == (2000, 250, 246, 125, 5)
    assert a.p10_pct <= a.median_pct <= a.p90_pct and 0 <= a.share_loss <= 1


def test_column_order_does_not_change_the_result():
    r = joint()
    assert sim(r) == sim(r[["BBB", "AAA"]])


def test_bootstrap_maths_on_constant_returns():
    idx = list(pd.bdate_range("2025-01-01", periods=30).date)
    r = pd.DataFrame({"AAA": [0.01] * 30}, index=idx)
    out = simulate(r, {"AAA": 100_000}, 1_000_000, 1_000_000, 2, draws=100, block=5, seed=1, fees_now_pkr=100.0, exit_fee_pct={"AAA": 0.2},
                   target_pct=1.0, max_loss_per_day_pct=2.0)
    pnl = 100_000 * (1.01 ** 2 - 1) - 100 - 100_000 * 1.01 ** 2 * 0.002          # 2,010 - 100 - 204.02
    assert out.mean_pct == pytest.approx(pnl / 1_000_000 * 100) and out.share_loss == 0 and out.share_reach_target == 0
    assert out.share_days_over_daily_limit == 0


def test_daily_loss_check_and_paths_shape():
    idx = list(pd.bdate_range("2025-01-01", periods=30).date)
    r = pd.DataFrame({"AAA": [-0.05] * 30}, index=idx)
    out = simulate(r, {"AAA": 500_000}, 1_000_000, 1_000_000, 1, draws=50, block=5, seed=1, fees_now_pkr=0, exit_fee_pct={}, target_pct=0.5,
                   max_loss_per_day_pct=2.0)
    assert out.share_days_over_daily_limit == 1.0 and out.worst_day_pct_of_capital == pytest.approx(-2.5)
    p = draw_paths(30, 5, 2, 10, 0)
    assert p.shape == (10, 5) and p.max() < 30
    with pytest.raises(ValueError):
        draw_paths(3, 2, 5, 10, 0)
    assert simulate(r, {}, 1, 1, 1, draws=10, block=5, seed=1, fees_now_pkr=0, exit_fee_pct={}, target_pct=0, max_loss_per_day_pct=1) is None
