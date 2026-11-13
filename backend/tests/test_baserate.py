"""Base-rate items (D34): correct on hand-made series, windows that cross a break left out, nothing from after the item's date, and how the
bundle and the context treat them."""

import statistics
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app.data.quant.baserate import MIN_WINDOWS, baserate_items, horizon_of, is_baserate, window_returns
from app.data.quant.indicators import IndicatorParams
from app.evidence.bundle import build_bundle
from app.evidence.context import group_label, group_of, render_line, select_context
from tests.evidence_helpers import LAST, make_store

PARAMS = IndicatorParams()
DAY0 = date(2025, 1, 1)


def frame(closes):
    return pd.DataFrame({"date": [DAY0 + timedelta(days=i) for i in range(len(closes))], "close": [float(c) for c in closes]})


def from_returns(pcts, start=100.0):
    """Closes whose day-to-day returns are exactly `pcts` percent."""
    out = [start]
    for r in pcts:
        out.append(out[-1] * (1 + r / 100))
    return out


def items_for(df, h=None, **kw):
    got = baserate_items("OGDC", df, "psx_dps", "https://dps.psx.com.pk/", None, None, PARAMS, **kw)
    return {i.id: i for i in got if h is None or i.id.endswith(f"-H{h}")}


def by_hand(returns):
    """The statistics computed with the standard library only (a second implementation of the same definitions)."""
    q = statistics.quantiles(returns, n=10, method="inclusive")
    return q[0], statistics.median(returns), q[-1], statistics.stdev(returns), 100 * sum(r > 0 for r in returns) / len(returns)


# --- correctness on a hand-made series ------------------------------------------------

def test_one_day_distribution_matches_a_hand_computation():
    pattern = [1, -2, 3, -1, 2, -3, 4, -2, 1, 5]                       # percent, all inside the 10 % price limit
    pcts = (pattern * 6)[:60]
    df = frame(from_returns(pcts))
    item = items_for(df, 1)[f"OGDC-BASERATE-{df['date'].iloc[-1]}-H1"]
    p10, p50, p90, std, up = by_hand(pcts)                              # all 60 one-day windows lie in the last 250 rows
    v = item.values
    assert v["n_windows"] == 60 and v["n_left_out"] == 0 and v["lookback_days"] == 61
    assert v["p10_pct"] == pytest.approx(p10, abs=1e-3) and v["p50_pct"] == pytest.approx(p50, abs=1e-3) and v["p90_pct"] == pytest.approx(p90, abs=1e-3)
    assert v["std_pct"] == pytest.approx(std, abs=1e-3) and v["share_up_pct"] == pytest.approx(up, abs=1e-3)
    assert item.kind == "indicator" and item.ticker == "OGDC" and item.date == df["date"].iloc[-1] and item.value == pytest.approx(p50, abs=1e-3)


def test_two_day_windows_are_closes_two_rows_apart():
    pcts = [(i * 7 % 9) - 4 for i in range(80)]                         # a deterministic zig-zag in [-4, 4]
    closes = from_returns(pcts)
    df = frame(closes)
    two_day = [(closes[j + 2] / closes[j] - 1) * 100 for j in range(len(closes) - 2)]
    item = items_for(df, 2)[f"OGDC-BASERATE-{df['date'].iloc[-1]}-H2"]
    p10, p50, p90, std, up = by_hand(two_day)
    assert item.values["n_windows"] == len(two_day) == 79
    assert item.values["p10_pct"] == pytest.approx(p10, abs=1e-3) and item.values["p90_pct"] == pytest.approx(p90, abs=1e-3)
    assert item.values["std_pct"] == pytest.approx(std, abs=1e-3) and item.values["share_up_pct"] == pytest.approx(up, abs=1e-3)


def test_only_the_last_250_trading_days_count():
    pcts = [1.0] * 100 + [-1.0] * 249                                   # old rows: all up; the newest 250 rows: all down (249 returns)
    df = frame(from_returns(pcts))                                      # 350 closes
    item = items_for(df, 1)[f"OGDC-BASERATE-{df['date'].iloc[-1]}-H1"]
    assert item.values["lookback_days"] == 250 and item.values["n_windows"] == 249
    assert item.values["share_up_pct"] == 0.0 and item.values["p90_pct"] < 0                       # the up-moves of 100+ rows ago are outside


def test_the_text_spells_out_every_number_and_names_its_basis():
    pcts = [1, -2, 3, -1, 2, -3, 4, -2, 1, 5] * 3
    df = frame(from_returns(pcts))
    item = items_for(df, 5)[f"OGDC-BASERATE-{df['date'].iloc[-1]}-H5"]
    v = item.values
    for needle in (f"{v['p10_pct']:+.2f}%", f"{v['p50_pct']:+.2f}%", f"{v['p90_pct']:+.2f}%", f"{v['std_pct']:.2f}%", f"{v['share_up_pct']:.1f}%",
                   "5 trading days", "before fees", "not a forecast", "psx_dps", df["date"].iloc[-1].isoformat()):
        assert needle in item.text, needle
    assert item.source == "computed from psx_dps" and item.source_url and render_line(item).count(item.text[:40]) == 1
    assert "fields:" not in render_line(item)                                                      # indicators are rendered without a field list: the text must carry the numbers


def test_too_few_windows_give_no_item():
    df = frame(from_returns([1.0, -1.0] * 12))                          # 25 closes
    got = items_for(df)
    assert all(i.values["n_windows"] >= MIN_WINDOWS for i in got.values())
    assert f"OGDC-BASERATE-{df['date'].iloc[-1]}-H5" in got             # 20 windows of 5 days exist at the end
    short = frame(from_returns([1.0, -1.0] * 5))
    assert items_for(short) == {}


# --- windows that cross a break ----------------------------------------------------------

def test_windows_crossing_an_unadjusted_break_are_left_out():
    pcts = [1.0, -1.0] * 30
    closes = from_returns(pcts)
    closes[40:] = [c * 1.5 for c in closes[40:]]                        # a +50 % jump at row 40: beyond the limit, no clean ratio down: an unmatched break
    df = frame(closes)
    last = df["date"].iloc[-1]
    for h in (1, 2, 5):
        item = items_for(df, h)[f"OGDC-BASERATE-{last}-H{h}"]
        assert item.values["n_left_out"] == h                           # j in [40 - h, 39]
        assert item.values["n_windows"] == len(closes) - h - h
        assert item.values["p90_pct"] < 10 and item.values["p10_pct"] > -10          # the +50 % never enters
        assert f"{h} windows crossing a suspected bonus/split break were left out" in item.text


def test_a_matched_split_is_left_out_too_no_inferred_factor_enters():
    closes = from_returns([1.0, -1.0] * 30)
    closes[30:] = [c / 2 for c in closes[30:]]                           # a 2-for-1 style drop: matches factor 2, the indicators would adjust it
    df = frame(closes)
    item = items_for(df, 2)[f"OGDC-BASERATE-{df['date'].iloc[-1]}-H2"]
    assert item.values["n_left_out"] == 2 and item.values["p10_pct"] > -10


def test_window_returns_marks_exactly_the_windows_that_cross_the_break():
    close = np.array([100, 101, 102, 50, 51, 52, 53, 54.0])             # the break is between rows 2 and 3
    r1 = window_returns(close, [3], 1)
    assert [i for i, x in enumerate(r1) if np.isnan(x)] == [2]
    r2 = window_returns(close, [3], 2)
    assert [i for i, x in enumerate(r2) if np.isnan(x)] == [1, 2]
    assert window_returns(close, [3], 5).shape == (3,) and np.isnan(window_returns(close, [3], 5)).tolist() == [True, True, True]
    assert window_returns(close, [], 1)[0] == pytest.approx(1.0)


# --- no look-ahead ----------------------------------------------------------------------

def test_an_item_never_depends_on_later_prices():
    rng = np.random.default_rng(3)
    pcts = list(rng.normal(0, 2, 330).clip(-8, 8)) + [-60.0] + list(rng.normal(0, 2, 40).clip(-8, 8))     # a break near the end
    df = frame(from_returns(pcts))
    full = items_for(df)
    for cut in (120, 260, 331):
        cut_items = items_for(df.iloc[:cut])
        for id_, item in cut_items.items():
            assert full[id_] == item, id_                                # the same item whether or not the later rows exist
    assert any("left out" in i.text for i in full.values() if i.date > df["date"].iloc[331])


def test_start_and_end_limit_the_dates_but_not_the_history_used():
    df = frame(from_returns([1.0, -1.0] * 100))
    few = baserate_items("OGDC", df, "psx_dps", None, df["date"].iloc[150], df["date"].iloc[152], PARAMS)
    assert {i.date for i in few} == {df["date"].iloc[k] for k in (150, 151, 152)} and len(few) == 9
    assert all(i.values["n_windows"] >= 140 for i in few)               # the rows before `start` are used


# --- the bundle and the context ----------------------------------------------------------

def _store(tmp_path):
    df = frame([100 + (i % 7) - (i % 3) for i in range(300)])
    df["date"] = [d for d in pd.bdate_range(end=LAST, periods=300).date]
    extra = baserate_items("OGDC", df, "psx_dps", "https://dps.psx.com.pk/", None, None, PARAMS)
    return make_store(tmp_path, extra=extra), extra


def test_the_default_bundle_holds_the_latest_base_rate_of_each_horizon_and_the_latest_real_indicator(tmp_path):
    store, extra = _store(tmp_path)
    b = build_bundle(store, "OGDC", LAST)
    base = [i for i in b.items if is_baserate(i)]
    assert sorted(horizon_of(i) for i in base) == [1, 2, 5] and all(i.date == LAST for i in base)
    ind = [i for i in b.items if i.kind == "indicator" and not is_baserate(i)]
    assert [i.id for i in ind] == [f"OGDC-IND-{LAST}"]                  # the base rate is not "the latest indicator"
    earlier = build_bundle(store, "OGDC", LAST - timedelta(days=9))
    assert all(i.date <= LAST - timedelta(days=9) for i in earlier.items) and any(is_baserate(i) for i in earlier.items)
    assert not any(is_baserate(i) for i in build_bundle(store, "HBL", LAST).items)                  # ticker isolation: HBL has none here and gets none of OGDC's


def test_base_rates_sit_right_after_the_indicator_and_the_horizon_filter_drops_the_others(tmp_path):
    store, _ = _store(tmp_path)
    b = build_bundle(store, "OGDC", LAST)
    sel = select_context(b, 3500)
    ids = [s.item.id for s in sel.selected]
    assert ids[0] == f"OGDC-IND-{LAST}" and ids[1:4] == [f"OGDC-BASERATE-{LAST}-H{h}" for h in (1, 2, 5)]
    assert [s.group for s in sel.selected[:4]] == [0, 0, 0, 0] and group_of(sel.selected[1].item) == 0 and group_label(sel.selected[1].item) == "base rate"
    two = select_context(b, 3500, horizon_days=2)
    two_ids = [s.item.id for s in two.selected]
    assert f"OGDC-BASERATE-{LAST}-H2" in two_ids and f"OGDC-BASERATE-{LAST}-H1" not in two_ids and f"OGDC-BASERATE-{LAST}-H5" not in two_ids
    assert {d.id for d in two.dropped} >= {f"OGDC-BASERATE-{LAST}-H1", f"OGDC-BASERATE-{LAST}-H5"}
    assert all("another horizon" in d.reason for d in two.dropped if "BASERATE" in d.id)
    tight = select_context(b, 330, horizon_days=5)                                                  # a small budget still keeps the indicator and the right base rate first
    assert [s.item.id for s in tight.selected][:2] == [f"OGDC-IND-{LAST}", f"OGDC-BASERATE-{LAST}-H5"]
