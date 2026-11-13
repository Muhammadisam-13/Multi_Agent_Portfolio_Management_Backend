"""EvidenceIndex helpers and the claim matcher (numbers and dates against the cited item). Written now, used by Prompt 7's grounding checks."""

from datetime import date, datetime

import pytest

from app.evidence.claims import check_claim, extract_dates, extract_numbers
from app.evidence.index import DuplicateEvidenceId, EvidenceIndex, UnknownEvidenceId
from app.schemas import PKT, EvidenceBundle, EvidenceItem

IND = EvidenceItem(
    id="OGDC-IND-2026-10-30", ticker="OGDC", source="computed from psx_dps", kind="indicator", date=date(2026, 10, 30), value=306.78,
    values={"close": 306.78, "ret_5d": 2.9, "ret_1d": -0.19, "rsi_14": 50.1, "median_value_20": 469542641.0},
    text="OGDC indicators on 2026-10-30: close 306.78 PKR; 1-day return -0.19%; 5-day return +2.90%; RSI(14) 50.1; 20-day median traded value "
         "469,542,641 PKR; 20-day return minus KSE-100 -1.45 pts.")
FIL = EvidenceItem(
    id="OGDC-RESULT-2026-10-30-X", ticker="OGDC", source="psx_results", kind="filing", date=date(2026, 10, 30), value=13.6, values={"eps": 13.6},
    published_at=datetime(2026, 10, 30, 12, 32, tzinfo=PKT), details={"period_end": "2026-09-30", "title": "Financial results"},
    text="OGDC announced on 2026-10-30 its results for the quarter ended 30 September 2026: profit after taxation Rs 58,513.345 million, EPS Rs 13.60.")


# --- EvidenceIndex ------------------------------------------------------------------------------------------------------------------

def test_index_lookups_and_unknown_ids():
    ix = EvidenceIndex([FIL, IND])
    assert ix.exists(IND.id) and not ix.exists("NOPE") and ix.get("NOPE") is None and len(ix) == 2
    assert ix.get(IND.id) is IND and ix.date(IND.id) == date(2026, 10, 30)
    assert ix.numeric_fields(IND.id)["rsi_14"] == 50.1 and ix.numeric_fields(IND.id)["value"] == 306.78
    assert ix.numeric_fields(FIL.id) == {"value": 13.6, "eps": 13.6}
    for call in (ix.date, ix.numeric_fields, ix.text_numbers, ix.dates_of):
        with pytest.raises(UnknownEvidenceId):
            call("NOPE")
    assert 469542641.0 in ix.text_numbers(IND.id)                                         # "469,542,641" read with its thousands separators
    assert ix.dates_of(FIL.id)["details.period_end"] == date(2026, 9, 30) and ix.dates_of(FIL.id)["published_at"] == date(2026, 10, 30)


def test_index_ticker_and_date_indexes_are_ordered_and_capped_at_as_of():
    early = IND.model_copy(update={"id": "OGDC-IND-2026-10-29", "date": date(2026, 10, 29)})
    ix = EvidenceIndex([IND, early, FIL])
    assert [i.id for i in ix] == ["OGDC-IND-2026-10-29", "OGDC-IND-2026-10-30", "OGDC-RESULT-2026-10-30-X"]
    assert [i.id for i in ix.for_ticker("OGDC", date(2026, 10, 29))] == ["OGDC-IND-2026-10-29"]
    assert ix.latest("OGDC", "indicator", date(2026, 10, 29)).id == "OGDC-IND-2026-10-29" and ix.latest("OGDC", "news", date(2026, 11, 1)) is None
    assert ix.has_ticker("OGDC") and not ix.has_ticker("HBL") and ix.date_range() == (date(2026, 10, 29), date(2026, 10, 30))
    assert EvidenceIndex([]).date_range() is None


def test_index_duplicate_ids_are_an_error_and_it_can_wrap_a_bundle():
    with pytest.raises(DuplicateEvidenceId):
        EvidenceIndex([IND, IND])
    ix = EvidenceIndex.from_bundle(EvidenceBundle(ticker="OGDC", as_of=date(2026, 10, 30), items=(IND, FIL)))
    assert ix.ids() == {IND.id, FIL.id}


# --- extraction ---------------------------------------------------------------------------------------------------------------------

def values(text):
    return [n.value for n in extract_numbers(text) if not n.duration]


def test_ids_dates_and_names_with_digits_are_not_claimed_numbers():
    text = ("OGDC rose 1.3% (see QS-PSX-OGDC-20261030-1 and OGDC-PRICE-2026-11-11 and MACRO-NEWS-72a18f3023) on 2026-10-30; RSI(14) was 61, "
            "SMA20 held, KSE-100 and KSE100 fell 3.07 points.")
    assert values(text) == [1.3, 61.0, 3.07]
    assert extract_dates(text) == [date(2026, 10, 30)]


def test_signs_separators_suffixes_percent_and_durations():
    ns = {n.raw: n for n in extract_numbers("Profit Rs 58,513.345 million, EPS 13.6, gap -0.19%, up +2.9%, 1.5bn, 3 lakh, 20-day vol, 5 trading days, 52-week high")}
    assert ns["58,513.345 million"].value == 58513345000.0 and ns["1.5bn"].value == 1.5e9 and ns["3 lakh"].value == 3e5
    assert ns["-0.19%"].value == -0.19 and ns["-0.19%"].signed and ns["-0.19%"].percent and ns["+2.9%"].value == 2.9 and ns["13.6"].decimals == 1
    assert [n.raw for n in ns.values() if n.duration] == ["20", "5", "52"]
    assert extract_numbers("range 10-20 and a ex-2 name") and [n.value for n in extract_numbers("ex-2")] == []


def test_dates_in_several_forms_and_years_are_required():
    got = extract_dates("on 30 October 2026, Oct 29, 2026 and 2026-10-28; also 5 Nov")
    assert sorted(got) == [date(2026, 10, 28), date(2026, 10, 29), date(2026, 10, 30)]
    assert extract_dates("31 February 2026 and 99 Smarch 2026") == []


# --- matching -----------------------------------------------------------------------------------------------------------------------

def result(claim, item=IND, tol=1.0):
    return check_claim(claim, item, tol)


@pytest.mark.parametrize("claim,how", [
    ("OGDC closed at 306.78 PKR", "exact"),
    ("the close was 306.8", "tolerance"),                  # within 1 %
    ("RSI(14) at 50.1 and the RSI was 50", "tolerance"),
    ("a 5-day return of +2.9%", "exact"),
    ("a 5-day return of 2.90%", "exact"),
    ("one-day return of -0.2%", "rounded"),                 # -0.19 rounded to one decimal
    ("it fell 0.19% on the day", "sign_ignored"),           # no sign in the claim, the field is -0.19
    ("median traded value 469,542,641 PKR", "exact"),
    ("median traded value 469.5 million PKR", "tolerance"),
])
def test_numbers_that_match_a_field_within_tolerance_or_rounding(claim, how):
    r = result(claim)
    assert r.ok, r.mismatches
    assert how in {n.match for n in r.numbers if not n.skipped}


def test_numbers_that_do_not_match_are_reported_with_the_one_that_failed():
    r = result("OGDC closed at 320.00 PKR with an RSI of 50.1 and a 5-day return of 7%")
    assert not r.ok and [m.number.raw for m in r.mismatches] == ["320.00", "7%"]
    assert result("close 306.78", tol=0.0).ok and not result("close 306.9", tol=0.0).ok and result("close 306.9", tol=0.1).ok
    assert result("rsi 50.1").numbers[0].field == "rsi_14"                                 # the report names the field that matched


def test_numbers_only_in_the_text_match_too_and_a_claim_without_numbers_is_ok():
    r = result("profit after taxation was Rs 58,513 million and EPS Rs 13.60", FIL)
    assert r.ok and {n.field for n in r.numbers} == {"text", "value"}
    assert result("OGDC announced results", FIL).ok and result("OGDC announced results", FIL).numbers == ()
    assert not result("EPS was Rs 14.09", FIL).ok


def test_durations_ids_and_names_are_never_mismatches():
    r = result("the 20-day volatility, the 52-week range and QS-PSX-OGDC-20261030-1 (see OGDC-IND-2026-10-30) with KSE-100 at RSI(14) 50.1", IND)
    assert r.ok and [n.number.raw for n in r.numbers if n.skipped] == ["20", "52"]


def test_dates_match_the_item_date_publication_and_dates_in_details_or_text():
    assert result("results on 2026-10-30 for the quarter ended 30 September 2026", FIL).ok
    assert result("period end 2026-09-30", FIL).dates[0].field in ("details.period_end", "text.1")
    bad = result("announced on 2026-10-29", FIL)
    assert not bad.ok and bad.mismatches[0].value == date(2026, 10, 29)
    assert result("published 30 October 2026", FIL).ok and result("no date at all", FIL).dates == ()


def test_low_precision_claims_do_not_match_by_rounding_alone():
    for claim in ("a return of 0%", "RSI of 1", "a gain of 5%", "up 4 PKR", "volatility 9%"):
        assert not result(claim).ok, claim                      # 0, 1, 5, 4 and 9 are not within 5 % of any of the item's numbers
    assert result("RSI of 50").ok                               # 50 is within 1 % of 50.1
    assert result("a 5-day return of 2.9%").ok and result("a 5-day return of 3%").ok      # 3 is within 5 % of 2.9


def test_clock_times_are_not_numbers_and_loose_matches_are_listed():
    assert [n.value for n in extract_numbers("announced at 12:32:26 and again at 2:18 PM for 13.60")] == [13.6]
    r = result("it fell 0.19% and one-day return of -0.2%")
    assert r.ok and {n.match for n in r.loose} == {"sign_ignored", "rounded"} and result("close 306.78").loose == []


def test_lookalike_hyphens_and_spaces_are_read_like_the_ascii_ones():
    # the first real debate (Prompt 6) came back with U+2011 in "1‑day" and "2026‑10‑20": they must not become numbers 1, 20 and 2026
    from app.evidence.claims import extract_dates, extract_numbers, normalise_text
    assert normalise_text("1‑day 2026‑10‑20 5") == "1-day 2026-10-20 5"
    assert [n.value for n in extract_numbers("a 1‑day return of +0.19%, and Brent on 2026‑10‑20 was 115.22") if not n.duration] == [0.19, 115.22]
    assert [n.duration for n in extract_numbers("the 20‑day SMA")] == [True]
    assert extract_dates("on 2026‑10‑20") == [__import__("datetime").date(2026, 10, 20)]
