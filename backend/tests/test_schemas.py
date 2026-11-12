"""The no-look-ahead and ticker-isolation rules (CLAUDE.md) and the Prediction contract.

Modelled on Multi_Agent_Portfolio_Management_Backend/tests/test_bundle.py: the fixtures deliberately include future and
other-ticker items, so the rules are tested against data that would break them.
"""

from datetime import date, datetime

import pytest
from pydantic import ValidationError

from app.schemas import MACRO, EvidenceBundle, EvidenceItem, Prediction

AS_OF = date(2026, 6, 30)


def item(id_: str, ticker: str = "OGDC", day: date = date(2026, 6, 29), kind: str = "price", **kw) -> EvidenceItem:
    return EvidenceItem(id=id_, ticker=ticker, source="fake", kind=kind, date=day, text=f"text of {id_}", **kw)


# --- EvidenceItem -------------------------------------------------------------------------------------------

def test_item_defaults_to_psx_market():
    assert item("A").market == "PSX"


def test_item_is_frozen():
    it = item("A")
    with pytest.raises(ValidationError):
        it.text = "changed"


@pytest.mark.parametrize("field,value", [
    ("id", ""), ("id", "   "), ("ticker", "ogdc"), ("ticker", " OGDC"), ("kind", "rumour"),
    ("market", "NYSE"), ("sentiment", 1.5), ("sentiment", -1.1), ("credibility", 1.2), ("credibility", -0.1),
])
def test_item_rejects_bad_values(field, value):
    data = dict(id="A", ticker="OGDC", source="fake", kind="price", date=AS_OF, text="t")
    data[field] = value
    with pytest.raises(ValidationError):
        EvidenceItem(**data)


def test_item_rejects_datetime():
    with pytest.raises(ValidationError, match="without a time"):
        item("A", day=datetime(2026, 6, 29, 15, 30))


def test_item_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        EvidenceItem(id="A", ticker="OGDC", source="fake", kind="price", date=AS_OF, text="t", secret="x")


def test_item_round_trips_through_json():
    it = item("A", value=120.5, sentiment=0.2, credibility=0.9, source_url="https://dps.psx.com.pk/")
    assert EvidenceItem.model_validate_json(it.model_dump_json()) == it


# --- EvidenceBundle: no look-ahead ----------------------------------------------------------------------------

def test_item_dated_on_as_of_is_allowed():
    bundle = EvidenceBundle(ticker="OGDC", as_of=AS_OF, items=(item("A", day=AS_OF),))
    assert bundle.ids() == {"A"}


def test_item_dated_after_as_of_is_rejected():
    with pytest.raises(ValidationError, match="look-ahead"):
        EvidenceBundle(ticker="OGDC", as_of=AS_OF, items=(item("A"), item("FUTURE", day=date(2026, 7, 1))))


def test_future_macro_item_is_also_rejected():
    with pytest.raises(ValidationError, match="look-ahead"):
        EvidenceBundle(ticker="OGDC", as_of=AS_OF, items=(item("M", ticker=MACRO, kind="macro", day=date(2026, 7, 1)),))


def test_bundle_as_of_rejects_datetime():
    with pytest.raises(ValidationError, match="without a time"):
        EvidenceBundle(ticker="OGDC", as_of=datetime(2026, 6, 30, 9, 0))


# --- EvidenceBundle: ticker isolation ---------------------------------------------------------------------------

def test_market_level_items_are_allowed():
    bundle = EvidenceBundle(ticker="OGDC", as_of=AS_OF, items=(item("A"), item("M", ticker=MACRO, kind="macro")))
    assert bundle.ids() == {"A", "M"}


def test_other_tickers_items_are_rejected():
    with pytest.raises(ValidationError, match="ticker isolation"):
        EvidenceBundle(ticker="OGDC", as_of=AS_OF, items=(item("A"), item("B", ticker="HUBC")))


def test_bundle_for_macro_itself_is_rejected():
    with pytest.raises(ValidationError):
        EvidenceBundle(ticker=MACRO, as_of=AS_OF)


def test_duplicate_ids_are_rejected():
    with pytest.raises(ValidationError, match="duplicate"):
        EvidenceBundle(ticker="OGDC", as_of=AS_OF, items=(item("A"), item("A")))


def test_empty_bundle_is_allowed():
    assert EvidenceBundle(ticker="OGDC", as_of=AS_OF).items == ()


# --- Prediction ------------------------------------------------------------------------------------------------

def prediction(**kw) -> Prediction:
    data = dict(ticker="OGDC", as_of=AS_OF, horizon_days=5, direction="up", expected_move_pct=1.5,
                range_low_pct=-2.0, range_high_pct=4.0, confidence=0.55, cited_ids=["A"])
    data.update(kw)
    return Prediction(**data)


def test_valid_prediction():
    p = prediction()
    assert p.market == "PSX" and not p.abstained


def test_intraday_horizon_is_zero_days():
    assert prediction(horizon_days=0).horizon_days == 0


@pytest.mark.parametrize("kw", [
    {"confidence": 1.2}, {"confidence": -0.1}, {"horizon_days": -1}, {"direction": "sideways"},
    {"expected_move_pct": 5.0}, {"expected_move_pct": -3.0}, {"cited_ids": []},
])
def test_invalid_predictions_are_rejected(kw):
    with pytest.raises(ValidationError):
        prediction(**kw)


def test_abstention_needs_no_citations():
    p = prediction(abstained=True, direction="flat", expected_move_pct=0.0, confidence=0.0, cited_ids=[])
    assert p.abstained


# --- qualitative fields (D29) ------------------------------------------------------------------

def test_published_at_must_carry_a_time_zone_and_an_item_cannot_be_dated_before_it_was_published():
    from datetime import datetime, timedelta, timezone
    pkt = timezone(timedelta(hours=5))
    ok = EvidenceItem(id="A", ticker="OGDC", source="s", kind="news", date=date(2026, 11, 5), text="t", published_at=datetime(2026, 11, 5, 23, 30, tzinfo=pkt))
    assert ok.published_at.utcoffset() == timedelta(hours=5)
    with pytest.raises(ValueError, match="time zone"):
        EvidenceItem(id="A", ticker="OGDC", source="s", kind="news", date=date(2026, 11, 5), text="t", published_at=datetime(2026, 11, 5, 9, 0))
    with pytest.raises(ValueError, match="dated 2026-11-04"):
        EvidenceItem(id="A", ticker="OGDC", source="s", kind="news", date=date(2026, 11, 4), text="t", published_at=datetime(2026, 11, 5, 0, 5, tzinfo=pkt))
    # 22:00 UTC on the 4th is already the 5th in Pakistan: dated the 4th would be wrong
    with pytest.raises(ValueError):
        EvidenceItem(id="A", ticker="OGDC", source="s", kind="news", date=date(2026, 11, 4), text="t", published_at=datetime(2026, 11, 4, 22, 0, tzinfo=timezone.utc))


def test_the_new_kinds_and_fields_are_optional_and_unknown_fields_are_still_refused():
    from app.schemas import SourceRef
    plain = EvidenceItem(id="A", ticker="OGDC", source="s", kind="price", date=date(2026, 11, 5), text="t")
    assert plain.published_at is None and plain.category is None and plain.matched_alias is None and plain.details is None and plain.sources is None
    tone = EvidenceItem(id="T", ticker="MACRO", source="gdelt_tone", kind="tone", date=date(2026, 11, 5), text="t", details={"query": "q", "utc_day": True},
                        sources=(SourceRef(source="gdelt_tone", url="https://www.gdeltproject.org/"),))
    assert EvidenceItem.model_validate_json(tone.model_dump_json()) == tone
    assert EvidenceItem(id="F", ticker="MACRO", source="s", kind="flow", date=date(2026, 11, 5), text="t").kind == "flow"
    with pytest.raises(ValueError):
        EvidenceItem(id="A", ticker="OGDC", source="s", kind="news", date=date(2026, 11, 5), text="t", details={"nested": {"a": 1}})
