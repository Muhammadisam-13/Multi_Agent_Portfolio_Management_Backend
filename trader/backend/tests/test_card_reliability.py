"""Reliability label (D31) and the Dawn attribution on signal cards. Hand-made numbers only."""

from datetime import date

import pytest

from app.signals.cards import ExpectedMoveOut, card_to_item, reliability_of
from tests.test_signals_cards import build_store


def m(n=30, lo=0.2, hi=1.0, mean=0.6):
    return ExpectedMoveOut(mean_pct=mean, median_pct=mean, ci90_low_pct=lo, ci90_high_pct=hi, n_cases=n)


@pytest.mark.parametrize("move,label", [
    (m(), "supported"),                       # interval above zero, 30 cases
    (m(lo=-1.0, hi=-0.1, mean=-0.5), "supported"),   # interval below zero
    (m(n=20), "supported"),                   # exactly 20 cases is enough
    (m(lo=-0.3, hi=0.9), "weak"),             # interval includes zero
    (m(lo=0.0, hi=0.9), "weak"),              # touching zero counts as including it
    (m(lo=-0.9, hi=0.0), "weak"),
    (m(n=19), "no_history"),                  # under 20 cases, whatever the interval says
    (m(n=5, lo=-0.3, hi=0.9), "no_history"),
    (ExpectedMoveOut(mean_pct=0.5, median_pct=None, ci90_low_pct=None, ci90_high_pct=None, n_cases=40), "no_history"),   # interval missing
    (None, "no_history"),                     # no expected move at all (not enough history, MACRO)
])
def test_reliability_rule(move, label):
    assert reliability_of(move) == label


def test_every_card_has_a_label_that_follows_its_own_expected_move(tmp_path):
    _, store, _ = build_store(tmp_path)
    cards = store.cards("OGDC", date(2026, 11, 11), limit=500) + store.cards("HBL", date(2026, 11, 11), limit=500)
    assert cards
    for c in cards:
        assert set(c.reliability_by_horizon) == {"1d", "2d", "5d"}
        assert c.reliability == c.reliability_by_horizon["1d"] == reliability_of((c.expected_move_pct or {}).get("1d"))
        item = card_to_item(c)
        assert item.details["reliability"] == c.reliability and f"reliability {c.reliability}" in item.text
    assert {c.reliability for c in cards} & {"supported", "weak"}      # the 28 board meetings are calibrated
    assert all(c.reliability == "no_history" for c in store.cards("HBL", date(2026, 11, 11), limit=500))   # one results event: not enough history


def test_market_level_cards_have_no_history_label(tmp_path):
    _, store, _ = build_store(tmp_path)
    macro = store.cards("MACRO", date(2026, 11, 11), limit=50)
    assert macro and all(c.reliability == "no_history" and c.expected_move_pct is None for c in macro)


def test_dawn_cards_carry_the_attribution_and_psx_cards_do_not(tmp_path):
    _, store, _ = build_store(tmp_path)
    macro = store.cards("MACRO", date(2026, 11, 11), limit=50)           # the fixture's only market item is a Dawn headline
    assert macro and all(c.attribution == ["Source: Dawn"] for c in macro)
    item = card_to_item(macro[0])
    assert "Source: Dawn" in item.text and item.details["attribution"] == "Source: Dawn"
    own = store.cards("OGDC", date(2026, 11, 11), limit=5)
    assert all(c.attribution == [] and "Source: Dawn" not in card_to_item(c).text for c in own)
