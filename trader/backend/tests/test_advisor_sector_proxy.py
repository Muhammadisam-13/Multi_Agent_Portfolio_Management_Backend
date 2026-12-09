"""Advisor build plan B2: the correlation-group proxy for sectors (deterministic, labelled a proxy, no future leakage). Synthetic returns only."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from app.advisor.scorecard import build_scorebook, scorecard
from app.advisor.sector_proxy import PROXY_NOTE, correlation_groups
from tests.portfolio_helpers import frame, psettings

END = date(2026, 12, 8)


def blocks(n_days=300, end=END) -> dict[str, pd.Series]:
    """Two blocks moving together (banks, cements) and one loner, as daily returns indexed by date."""
    days = list(pd.bdate_range(end=end, periods=n_days).date)
    rng = np.random.default_rng(7)
    bank, cement = rng.normal(0, 0.01, n_days), rng.normal(0, 0.01, n_days)
    out = {}
    for k, t in enumerate(("HBL", "MCB", "UBL")):
        out[t] = pd.Series(bank + rng.normal(0, 0.004, n_days), index=days)
    for t in ("LUCK", "DGKC"):
        out[t] = pd.Series(cement + rng.normal(0, 0.004, n_days), index=days)
    out["SYS"] = pd.Series(rng.normal(0, 0.01, n_days), index=days)
    return out


def test_groups_follow_the_correlated_blocks():
    p = correlation_groups(blocks(), END, 0.5, 120)
    assert p.members["P1"] == ("HBL", "MCB", "UBL") and p.members["P2"] == ("DGKC", "LUCK") and p.members["P3"] == ("SYS",)
    assert p.groups["SYS"] == "P3"
    assert "not a sector" in p.label_of("HBL") and p.label_of("HBL").startswith("P1 (proxy")
    assert "not scored" in p.label_of("NOPE")


def test_deterministic_and_order_free():
    r = blocks()
    a = correlation_groups(r, END, 0.5, 120)
    b = correlation_groups(dict(reversed(list(r.items()))), END, 0.5, 120)
    assert a == b


def test_threshold_is_a_setting():
    assert len(correlation_groups(blocks(), END, 0.99, 120).members) == 6          # nothing merges
    assert len(correlation_groups(blocks(), END, -1.0, 120).members) == 1          # everything merges


def test_too_little_overlap_counts_as_uncorrelated():
    r = blocks()
    r["MCB"] = r["MCB"].iloc[-50:]                                                  # only 50 common days
    p = correlation_groups(r, END, 0.5, 120)
    assert p.groups["MCB"] != p.groups["HBL"]


def test_returns_after_as_of_are_refused():
    r = blocks(end=END + timedelta(days=7))
    with pytest.raises(AssertionError, match="look-ahead"):
        correlation_groups(r, END, 0.5, 120)


def test_no_future_leakage_through_the_scorebook(tmp_path):
    s = psettings(tmp_path, advisor_cluster_max_share=1.0)          # 5 stocks: a 3-stock group would exceed the default 20 % cap
    factor = np.random.default_rng(11).normal(0, 0.012, 700)
    fr = {t: frame(20 + k, n=700, end=END, start=100, factor=factor) for k, t in enumerate(("HBL", "MCB", "UBL"))}
    fr.update({t: frame(40 + k, n=700, end=END, start=100) for k, t in enumerate(("SYS", "TRG"))})
    as_of = END - timedelta(days=90)
    later_changed = {t: f.assign(close=np.where(f["date"] > as_of, np.linspace(50, 500, len(f)), f["close"])) for t, f in fr.items()}
    a = build_scorebook(fr, as_of, s, "synthetic").proxy
    b = build_scorebook(later_changed, as_of, s, "synthetic").proxy
    assert a == b and a.members["P1"] == ("HBL", "MCB", "UBL")
    card = scorecard(build_scorebook(fr, as_of, s, "synthetic"), "MCB", "moderate", "balanced")
    assert PROXY_NOTE in card.sector_proxy


# --- B2c (D46): market move removed, size cap ---------------------------------------------------------------------------------------------
def market_universe(n_loners=20, cluster=5, seed=21, n_days=260, end=END, market_sd=0.02, cluster_sd=0.012, idio_sd=0.006):
    """A strong common market factor in every stock, plus two real clusters (A, B) of `cluster` stocks and `n_loners` stocks with no cluster."""
    days = list(pd.bdate_range(end=end, periods=n_days).date)
    rng = np.random.default_rng(seed)
    m, a, b = rng.normal(0, market_sd, n_days), rng.normal(0, cluster_sd, n_days), rng.normal(0, cluster_sd, n_days)
    out = {}
    for i in range(cluster):
        out[f"A{i:02d}"] = pd.Series(m + a + rng.normal(0, idio_sd, n_days), index=days)
        out[f"B{i:02d}"] = pd.Series(m + b + rng.normal(0, idio_sd, n_days), index=days)
    for i in range(n_loners):
        out[f"L{i:02d}"] = pd.Series(m + rng.normal(0, cluster_sd, n_days), index=days)
    return out


def test_market_factor_with_two_clusters_splits_into_the_two_clusters():
    r = market_universe()
    raw = correlation_groups(r, END, 0.5, 120, remove_market=False)                   # B2's method: one big group
    assert len(raw.members["P1"]) == 30 and not raw.market_removed
    p = correlation_groups(r, END, 0.5, 120, max_share=0.2)
    a, b = tuple(f"A{i:02d}" for i in range(5)), tuple(f"B{i:02d}" for i in range(5))
    assert {p.members["P1"], p.members["P2"]} == {a, b}
    assert all(len(m) == 1 for lab, m in p.members.items() if lab not in ("P1", "P2"))  # the loners stay alone
    assert p.market_removed and p.used_corr == 0.5 and not p.cap_raised and p.max_size == 6
    assert "market's move removed" in p.label_of("A00") and "not a sector" in p.label_of("A00")


def test_market_residuals_subtract_the_daily_equal_weight_mean():
    from app.advisor.sector_proxy import market_residuals

    days = list(pd.bdate_range(end=END, periods=3).date)
    r = {"X": pd.Series([0.01, 0.02, 0.03], index=days), "Y": pd.Series([0.03, 0.00, np.nan], index=days)}
    res = market_residuals(r)
    assert res["X"].tolist() == pytest.approx([-0.01, 0.01, 0.0])                    # day 3: only X has a return, so the mean is X's own
    assert res["Y"].iloc[:2].tolist() == pytest.approx([0.01, -0.01]) and np.isnan(res["Y"].iloc[2])


def test_size_cap_raises_the_threshold_until_no_group_is_too_large():
    r = market_universe(n_loners=18, cluster=6, cluster_sd=0.02)                       # 30 stocks, two clusters of 6
    big = {f"C{i:02d}": s for i, s in enumerate(v for k, v in sorted(r.items()) if k[0] in "AB")}
    r2 = {**{k: v for k, v in r.items() if k[0] == "L"}, **big}                           # A and B relabelled C00..C11: still two blocks of 6
    tight = correlation_groups(r, END, 0.2, 120, max_share=0.1)                           # cap 3 stocks: each 6-block must split
    assert tight.max_size == 3 and tight.cap_raised and tight.used_corr > 0.2
    assert max(len(m) for m in tight.members.values()) <= 3
    # the threshold used is the FIRST step that meets the cap: one step lower, a group would be too large
    lower = correlation_groups(r, END, round(tight.used_corr - 0.01, 10), 120)
    assert max(len(m) for m in lower.members.values()) > 3
    # and the groups are exactly those of clustering at the threshold used, without a cap
    same = correlation_groups(r, END, tight.used_corr, 120)
    assert same.members == tight.members
    loose = correlation_groups(r, END, 0.2, 120, max_share=0.2)                           # cap 6: the blocks fit, nothing raised
    assert loose.used_corr == 0.2 and not loose.cap_raised and sorted(len(m) for m in loose.members.values())[-2:] == [6, 6]
    assert correlation_groups(r2, END, 0.2, 120, max_share=0.1).used_corr == tight.used_corr


def test_cap_terminates_with_singletons_when_needed():
    r = market_universe(n_loners=2, cluster=4)                                           # 10 stocks
    p = correlation_groups(r, END, -1.0, 120, max_share=0.05)                             # cap 1 stock: no group at all
    assert p.max_size == 1 and len(p.members) == 10 and p.used_corr > 0.5


def test_b2c_proxy_is_deterministic_and_order_free():
    r = market_universe(seed=5)
    a = correlation_groups(r, END, 0.5, 120, max_share=0.2)
    b = correlation_groups(dict(reversed(list(r.items()))), END, 0.5, 120, max_share=0.2)
    c = correlation_groups(dict(sorted(r.items(), key=lambda kv: kv[0][::-1])), END, 0.5, 120, max_share=0.2)
    assert a == b == c
    tight = [correlation_groups(r, END, 0.2, 120, max_share=0.1) for _ in range(3)]
    assert tight[0] == tight[1] == tight[2]


def test_scorebook_uses_the_cap_settings_and_records_the_threshold(tmp_path):
    s = psettings(tmp_path, advisor_cluster_max_share=0.1, advisor_cluster_min_corr=0.0)
    factor = np.random.default_rng(12).normal(0, 0.012, 500)
    fr = {f"G{k}": frame(60 + k, n=500, end=END, start=100, factor=factor) for k in range(5)}
    fr.update({f"Z{k}": frame(90 + k, n=500, end=END, start=100) for k in range(15)})
    book = build_scorebook(fr, END, s, "synthetic")
    assert book.proxy.max_size == 2 and book.proxy.used_corr >= 0.0
    assert max(len(m) for m in book.proxy.members.values()) <= 2
    assert book.items["G0"].details["sector_proxy_threshold"] == book.proxy.used_corr
