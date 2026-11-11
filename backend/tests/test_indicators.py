"""Indicators: values checked by hand on small series, no look-ahead, flags."""

import math

import numpy as np
import pandas as pd
import pytest

from app.data.quant.indicators import (
    IndicatorParams,
    atr,
    compute_indicators,
    detect_unadjusted_jumps,
    rsi,
)
from tests.quant_helpers import FIXTURES, make_prices, random_walk


def test_atr_wilder_by_hand():
    # TR: r1 = max(2, |11-9|, |9-9|) = 2; r2 = 2; r3 = max(3, |14-11|, 0) = 3; r4 = max(2, |13-13|, |11-13|) = 2
    df = pd.DataFrame({"high": [10, 11, 12, 14, 13], "low": [8, 9, 10, 11, 11], "close": [9, 10, 11, 13, 12]}, dtype=float)
    out = atr(df, 3)
    assert out.iloc[:3].isna().all()
    assert out.iloc[3] == pytest.approx((2 + 2 + 3) / 3)                  # first value: mean of TR rows 1..3
    assert out.iloc[4] == pytest.approx((7 / 3 * 2 + 2) / 3)              # Wilder: (prev * 2 + TR) / 3 = 2.2222


def test_rsi_wilder_by_hand():
    close = pd.Series([10, 11, 12, 11, 13, 12], dtype=float)             # changes +1 +1 -1 +2 -1
    out = rsi(close, 3)
    assert out.iloc[:3].isna().all()
    assert out.iloc[3] == pytest.approx(100 - 100 / (1 + (2 / 3) / (1 / 3)))                    # RS 2 -> 66.667
    assert out.iloc[4] == pytest.approx(100 - 100 / (1 + ((2 / 3 * 2 + 2) / 3) / ((1 / 3 * 2) / 3)))   # RS 5 -> 83.333
    assert out.iloc[5] == pytest.approx(60.6061, abs=1e-3)


def test_rsi_edge_cases():
    assert rsi(pd.Series(np.arange(1.0, 10.0)), 3).iloc[-1] == 100.0            # only gains
    assert rsi(pd.Series([5.0] * 9), 3).iloc[-1] == 50.0                        # flat


def test_values_on_a_linear_series_by_hand():
    # tests/fixtures/quant/linear_25.csv: close 100..124, open = close - .5, high/low = close +- 1, volume 1000..1240;
    # benchmark_25.csv: 1000, 1005 ... 1120. Both are short enough to read in full (see the README next to them).
    df = pd.read_csv(FIXTURES / "linear_25.csv", parse_dates=["date"])
    bench_df = pd.read_csv(FIXTURES / "benchmark_25.csv", parse_dates=["date"])
    bench = pd.Series(bench_df["close"].to_numpy(), index=bench_df["date"].dt.date)
    ind = compute_indicators(df.assign(date=df["date"].dt.date), bench).iloc[-1]
    assert ind["close"] == 124
    assert ind["ret_1d"] == pytest.approx((124 / 123 - 1) * 100)
    assert ind["ret_5d"] == pytest.approx((124 / 119 - 1) * 100)
    assert ind["ret_20d"] == pytest.approx((124 / 104 - 1) * 100)
    assert ind["sma_20"] == pytest.approx(114.5)                                  # mean of 105..124
    assert ind["sma_20_gap_pct"] == pytest.approx((124 / 114.5 - 1) * 100)
    assert math.isnan(ind["sma_50"])                                              # only 25 rows
    assert ind["gap_pct"] == pytest.approx((123.5 / 123 - 1) * 100)               # open 123.5 vs previous close 123
    assert ind["atr_14"] == pytest.approx(2.0)                                    # every TR is 2 (H-L)
    assert ind["rsi_14"] == 100.0
    # previous 20 volumes 1040..1230: mean 1135, std 10 * sqrt(20 * 21 / 12) = 59.1608 ; today 1240
    assert ind["volume_z_20"] == pytest.approx((1240 - 1135) / (10 * math.sqrt(35)))
    assert ind["median_value_20"] == pytest.approx(np.median([(100 + i) * (1000 + 10 * i) for i in range(5, 25)]))
    assert ind["rel_strength_20d"] == pytest.approx((124 / 104 - 1120 / 1020) * 100)
    assert math.isnan(ind["dist_52w_high_pct"])                                   # a year needs 252 rows
    daily = df["close"].pct_change().tail(20)
    assert ind["vol_20d"] == pytest.approx(daily.std(ddof=1) * 100)


def test_52_week_distances_use_high_and_low():
    df = make_prices(260).assign(date=lambda d: d["date"].dt.date)                # close 100..359
    ind = compute_indicators(df).iloc[-1]
    # last 252 rows are closes 108..359: highest high 360, lowest low 107
    assert ind["dist_52w_high_pct"] == pytest.approx((359 / 360 - 1) * 100)
    assert ind["dist_52w_low_pct"] == pytest.approx((359 / 107 - 1) * 100)


def test_relative_strength_is_nan_without_a_benchmark():
    ind = compute_indicators(make_prices(30).assign(date=lambda d: d["date"].dt.date))
    assert ind["rel_strength_20d"].isna().all()


def test_indicators_never_look_ahead():
    """The value for a date is identical whether the series stops there or continues for months."""
    df = random_walk(300)
    bench = pd.Series(np.linspace(1000, 1500, 300) + np.sin(np.arange(300)), index=df["date"])
    full = compute_indicators(df, bench)
    for k in (60, 120, 200, 299):
        part = compute_indicators(df.iloc[:k + 1], bench.iloc[:k + 1])
        a, b = full.iloc[k], part.iloc[k]
        pd.testing.assert_series_equal(a, b, check_names=False)


def test_unadjusted_jump_is_flagged_not_a_return():
    df = make_prices(40, start_close=100, step=0.0).assign(date=lambda d: d["date"].dt.date)
    df.loc[30:, "close"] = 90.0                       # a 10 % drop in one session: beyond 7.5 % + 1 %
    df.loc[30:, ["open", "high", "low"]] = [90.0, 90.5, 89.5]
    flags = detect_unadjusted_jumps(df, 7.5, 1.0)
    assert list(flags[flags].index) == [30]
    ind = compute_indicators(df, params=IndicatorParams(limit_pct=7.5))
    assert ind["jump_20d"].iloc[30] == 1 and ind["jump_20d"].iloc[-1] == 1 and ind["jump_20d"].iloc[29] == 0
    assert ind["jump_252d"].iloc[-1] == 1


@pytest.mark.parametrize("move_pct, flagged", [(8.4, False), (8.6, True), (-8.4, False), (-8.6, True), (7.5, False)])
def test_jump_threshold_is_limit_plus_tolerance(move_pct, flagged):
    df = pd.DataFrame({"close": [100.0, 100.0 * (1 + move_pct / 100)]})
    assert bool(detect_unadjusted_jumps(df, 7.5, 1.0).iloc[1]) is flagged


def test_limit_proximity_flag_follows_the_setting():
    df = make_prices(30, step=0.0).assign(date=lambda d: d["date"].dt.date)
    df.loc[29, "close"] = 107.0                       # +7 %
    df.loc[28, "close"] = 100.0
    near = compute_indicators(df, params=IndicatorParams(limit_pct=7.5, near_fraction=0.9)).iloc[-1]["limit_proximity"]
    far = compute_indicators(df, params=IndicatorParams(limit_pct=10.0, near_fraction=0.9)).iloc[-1]["limit_proximity"]
    assert near == 1.0 and far == 0.0                 # 7 >= 6.75 but 7 < 9
    df.loc[29, "close"] = 93.0
    assert compute_indicators(df, params=IndicatorParams(limit_pct=7.5)).iloc[-1]["limit_proximity"] == -1.0


def test_missing_columns_are_rejected():
    with pytest.raises(ValueError, match="missing columns"):
        compute_indicators(make_prices(5).drop(columns=["volume"]))
