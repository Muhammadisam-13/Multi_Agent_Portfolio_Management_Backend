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
    s = psettings(tmp_path)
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
