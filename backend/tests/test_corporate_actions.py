"""Corporate actions (D27) on hand-made series: clean-ratio back-adjustment, unmatched breaks, no look-ahead, dated limit."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.core.config import Settings
from app.data.quant.corporate_actions import CLEAN_FACTORS, adjust_for_events, find_events, match_factor
from app.data.quant.indicators import IndicatorParams, compute_indicators
from app.data.quant.items import indicator_items
from app.data.quant.limits import PriceLimitSchedule
from app.data.quant.prices import prices_to_items
from tests.quant_helpers import random_walk


def frame(closes, volume=1000.0, start=date(2026, 1, 5)):
    days = [d.date() for d in pd.bdate_range(start, periods=len(closes))]
    c = np.asarray(closes, dtype=float)
    return pd.DataFrame({"date": days, "open": c, "high": c * 1.01, "low": c * 0.99, "close": c,
                         "volume": np.full(len(c), volume), "is_anomaly": False})


def with_break(before, after, n_before=60, n_after=30, wiggle=False):
    closes = [before] * n_before + [after] * n_after
    if wiggle:
        closes = [c * (1 + 0.002 * ((i % 5) - 2)) for i, c in enumerate(closes)]
    return frame(closes)


LIMITS = lambda n, pct=10.0: np.full(n, pct)     # noqa: E731


# --- matching ------------------------------------------------------------------------------------------

def test_luck_like_split_matches_factor_5_with_the_real_day_move_left_over():
    f, residual, _ = match_factor(1751.45, 358.88, 10.0, 5.0)
    assert f == 5.0 and residual == pytest.approx(2.45, abs=0.01)           # -79.5 % as printed, +2.45 % in reality


def test_ubl_like_bonus_matches_factor_2():
    f, residual, _ = match_factor(524.19, 261.81, 10.0, 5.0)
    assert f == 2.0 and abs(residual) < 0.2


@pytest.mark.parametrize("factor", CLEAN_FACTORS)
def test_every_clean_ratio_is_recognised_with_a_small_day_move(factor):
    f, residual, _ = match_factor(100.0, 100.0 / factor * 1.02, 10.0, 5.0)    # the stock also rose 2 % that day
    assert f == factor and residual == pytest.approx(2.0)


@pytest.mark.parametrize("ratio", [3.0, 1.1765, 7.0])                       # 3, 15 % drop, 7: no clean ratio inside 5 %
def test_a_ratio_that_is_not_clean_stays_unmatched(ratio):
    f, residual, why = match_factor(100.0, 100.0 / ratio, 10.0, 5.0)
    assert f is None and residual is None and "clean ratio" in why


def test_an_upward_jump_is_never_adjusted():
    f, _, why = match_factor(100.0, 160.0, 10.0, 5.0)
    assert f is None and "upward" in why


def test_two_factors_that_both_fit_within_the_price_limit_are_ambiguous_not_guessed():
    f, _, why = match_factor(100.0, 100.0 / 1.375, 10.0, 12.0)              # 1.25 gives -9.1 %, 1.5 gives +9.1 %
    assert f is None and "ambiguous" in why


def test_small_moves_cash_dividends_and_small_bonuses_make_no_event():
    df = frame([100, 100, 96, 96, 97, 108.5, 108.5])                        # -4 %, +11.9 % is a break (limit 10 + 1), 8.5 is not
    events = find_events(df, LIMITS(len(df)))
    assert [e.index for e in events] == [5]                                 # 97 -> 108.5 is +11.86 %; nothing else


def test_events_depend_only_on_rows_up_to_their_own_date():
    df = with_break(1751.45, 358.88)
    full = find_events(df, LIMITS(len(df)))
    part = find_events(df.iloc[:61], LIMITS(61))
    assert full == part and len(full) == 1 and full[0].matched


# --- adjustment ------------------------------------------------------------------------------------------

def test_earlier_prices_are_divided_and_volumes_multiplied_the_raw_close_is_kept():
    df = with_break(500.0, 100.0, 5, 3)
    adj = adjust_for_events(df, find_events(df, LIMITS(len(df))))
    assert adj["close"].tolist() == [100.0] * 8
    assert adj["raw_close"].tolist() == [500.0] * 5 + [100.0] * 3
    assert adj["volume"].tolist() == [5000.0] * 5 + [1000.0] * 3
    assert df["close"].iloc[0] == 500.0                                      # the input frame is not changed


def test_two_events_compound():
    df = frame([400.0] * 5 + [200.0] * 5 + [100.0] * 5)
    adj = adjust_for_events(df, find_events(df, LIMITS(len(df))))
    assert adj["close"].tolist() == [100.0] * 15


def test_a_matched_split_does_not_become_a_fake_return():
    df = with_break(1751.45, 358.88, wiggle=True)
    ind = compute_indicators(df)
    day = date.fromisoformat(str(df["date"].iloc[60]))
    row = ind.loc[day]
    assert row["ret_1d"] == pytest.approx(2.45, abs=1.0) and row["ret_20d"] > -5     # not -79.5 %
    assert row["vol_20d"] < 5 and ind["ret_20d"].min() > -5
    assert row["close"] == df["close"].iloc[60]                                      # the raw close is what is shown
    assert row["limit_proximity"] == 0.0                                             # not "at the lower limit"
    before = ind.loc[df["date"].iloc[59]]
    assert before["close"] == pytest.approx(1751.45 * (1 + 0.002 * (59 % 5 - 2)))    # point in time: printed price on that day


def test_atr_before_a_later_split_is_in_the_prices_printed_that_day():
    df = with_break(1000.0, 200.0, 40, 30, wiggle=True)
    full = compute_indicators(df)
    early = compute_indicators(df.iloc[:40])
    assert full["atr_14"].iloc[39] == pytest.approx(early["atr_14"].iloc[39])


def test_indicators_never_look_ahead_across_a_split():
    df = random_walk(300)
    df.loc[200:, ["open", "high", "low", "close"]] = df.loc[200:, ["open", "high", "low", "close"]].to_numpy() / 4     # 4:1 split
    df.loc[200:, "volume"] = df.loc[200:, "volume"] * 4
    full = compute_indicators(df)
    for k in (100, 199, 200, 230, 299):
        part = compute_indicators(df.iloc[:k + 1])
        pd.testing.assert_series_equal(full.iloc[k], part.iloc[k], check_names=False)


# --- unmatched break: windows are excluded ----------------------------------------------------------------

def test_a_break_without_a_clean_ratio_leaves_out_every_window_that_crosses_it():
    df = with_break(100.0, 100.0 / 3.0, 80, 80, wiggle=True)                         # ratio 3: no clean factor
    ind = compute_indicators(df)
    e = find_events(df, LIMITS(len(df)))[0]
    assert not e.matched
    i = e.index
    assert pd.isna(ind["ret_1d"].iloc[i]) and pd.notna(ind["ret_1d"].iloc[i + 1])
    assert ind["ret_5d"].iloc[i:i + 5].isna().all() and pd.notna(ind["ret_5d"].iloc[i + 5])
    assert ind["vol_20d"].iloc[i:i + 20].isna().all() and pd.notna(ind["vol_20d"].iloc[i + 20])
    assert ind["sma_50_gap_pct"].iloc[i:i + 50].isna().all() and pd.notna(ind["sma_50_gap_pct"].iloc[i + 50])
    assert ind["rsi_14"].iloc[i:i + 70].isna().all() and pd.notna(ind["rsi_14"].iloc[i + 70])
    assert ind["limit_proximity"].isna().iloc[i]
    assert pd.notna(ind["ret_20d"].iloc[i - 1]) and pd.notna(ind["vol_20d"].iloc[i - 1])   # rows before the break are untouched


def test_the_item_text_says_what_was_done_and_keeps_the_raw_close():
    df = with_break(1751.45, 358.88)
    p = IndicatorParams(limit_schedule=PriceLimitSchedule([(date(2023, 11, 11), 10.0)]))
    last = indicator_items("LUCK", df, None, "psx_dps", None, None, None, p)[-1]
    assert "adjusted by inferred factor 5" in last.text and "close 358.88 PKR" in last.text and "-79." in last.text
    assert "never adjusted" in last.text and last.values["close"] == 358.88
    first = indicator_items("LUCK", df, None, "psx_dps", None, None, None, p)[59]             # the day before: nothing is known yet
    assert "adjusted by inferred factor" not in first.text

    bad = with_break(100.0, 100.0 / 3.0)
    t = indicator_items("X", bad, None, "psx_dps", None, None, None, p)[-1].text
    assert "NOT adjusted" in t and "left out" in t


def test_price_items_label_both_cases():
    items = prices_to_items("LUCK", with_break(1751.45, 358.88, 5, 3), "psx_dps", None)
    event = items[5]
    assert "adjusted by inferred factor 5" in event.text and "+2.45% vs previous close 1751.45 after adjusting" in event.text
    assert "-79.51% as printed" in event.text and "close 358.88" in event.text and event.value == 358.88
    plain = prices_to_items("X", with_break(100.0, 100.0 / 3.0, 5, 3), "psx_dps", None)[5]
    assert "Suspected unadjusted corporate action" in plain.text and "excluded" in plain.text


# --- dated price limit ----------------------------------------------------------------------------------

def test_the_limit_schedule_picks_the_entry_in_force_and_never_invents_older_values():
    s = PriceLimitSchedule([(date(2024, 1, 1), 7.5), (date(2025, 1, 1), 10.0)])
    assert s.at(date(2024, 6, 1)) == (7.5, True) and s.at(date(2025, 1, 1)) == (10.0, True) and s.current == 10.0
    assert s.at(date(2020, 1, 1)) == (7.5, False)                           # before the first entry: earliest value, flagged unknown


def test_a_changing_limit_changes_what_counts_as_a_break():
    sched = PriceLimitSchedule([(date(2026, 1, 1), 7.5), (date(2026, 3, 1), 10.0)])
    closes = [100.0] * 30 + [90.8] + [90.8] * 40 + [81.7] + [81.7] * 5         # -9.2 % in Feb (limit 7.5 -> break), -10 % later is at the limit
    df = frame(closes, start=date(2026, 1, 12))
    p = IndicatorParams(limit_schedule=sched)
    ind = compute_indicators(df, params=p)
    jumps = ind.index[ind["jump_20d"].diff().fillna(0) > 0]
    assert len(jumps) == 1 and jumps[0] < date(2026, 3, 1)


def test_schedule_validation():
    with pytest.raises(ValueError):
        PriceLimitSchedule([])
    with pytest.raises(ValueError):
        PriceLimitSchedule([(date(2024, 1, 1), 10), (date(2024, 1, 1), 5)])
    with pytest.raises(ValueError):
        PriceLimitSchedule([(date(2024, 1, 1), 0)])


def test_settings_default_is_the_psx_notice_schedule_stepping_from_7_5_to_10_percent(monkeypatch):
    s = Settings(_env_file=None)
    assert s.price_limit_pct == 10.0 and len(s.price_limit_schedule) == 6
    sched = PriceLimitSchedule(s.price_limit_schedule)
    assert sched.at(date(2024, 5, 26)) == (7.5, True)                          # "existing level" before the notice
    assert sched.at(date(2024, 5, 27)) == (8.0, True) and sched.at(date(2024, 6, 21)) == (8.5, True)
    assert sched.at(date(2024, 7, 21)) == (9.5, True) and sched.at(date(2024, 7, 22)) == (10.0, True)
    assert sched.at(date(2026, 11, 11)) == (10.0, True) and sched.at(date(2023, 11, 10)) == (7.5, False)
    monkeypatch.setenv("PRICE_LIMIT_SCHEDULE", '[["2020-01-01", 7.5], ["2024-01-01", 10]]')
    s2 = Settings(_env_file=None)
    assert s2.price_limit_schedule == [(date(2020, 1, 1), 7.5), (date(2024, 1, 1), 10.0)] and s2.price_limit_pct == 10.0
    monkeypatch.setenv("PRICE_LIMIT_SCHEDULE", "[]")
    with pytest.raises(ValueError):
        Settings(_env_file=None)
