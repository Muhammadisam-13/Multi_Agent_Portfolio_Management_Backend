"""The numeric-role check (Prompt 7b, D37): which quantity a number in a claim is attached to, and whether it equals THAT field of the cited item.
Items copy the real text and fields of the stored runs (DGKC 2026-06-15, OGDC 2026-10-30). No network, no model."""

from datetime import date

import pytest

from app.evidence.roles import ALIASES, BY_KEY, check_roles, find_hits, quantity_values
from app.schemas import EvidenceItem

D = date(2026, 6, 15)


def item(id_, kind, text, value=None, values=None, ticker="DGKC") -> EvidenceItem:
    return EvidenceItem(id=id_, ticker=ticker, source="psx_dps", kind=kind, date=D, text=text, value=value, values=values)


IND = item("DGKC-IND-2026-06-15", "indicator",
           "DGKC indicators on 2026-06-15: close 221.05 PKR; 1-day return +7.14%; 5-day return +14.15%; 20-day return +22.75%; 20-day volatility (daily std) 2.93%; "
           "ATR(14) 8.29 PKR; RSI(14) 71.4; vs SMA20 +15.17%; vs SMA50 +19.48%; volume z-score vs prior 20 days +3.02; 20-day median traded value 723,075,401 PKR; "
           "from 52-week high -19.84%; from 52-week low +57.61%; overnight gap +9.01%; 20-day return minus KSE-100 +17.02 pts.", 221.05,
           {"close": 221.05, "ret_1d": 7.14, "ret_5d": 14.1492, "ret_20d": 22.75, "vol_20d": 2.93, "atr_14": 8.29, "rsi_14": 71.4, "sma_20_gap_pct": 15.17,
            "sma_50_gap_pct": 19.48, "volume_z_20": 3.02, "median_value_20": 723075401.0, "dist_52w_high_pct": -19.84, "dist_52w_low_pct": 57.61,
            "gap_pct": 9.01, "rel_strength_20d": 17.02})
BASE = item("DGKC-BASERATE-2026-06-15-H5", "indicator",
            "DGKC base rate for 5 trading days: 10th percentile -6.47%, median +0.33%, 90th percentile +8.82%, standard deviation 6.34%, share of up windows 53.1%.", 0.33,
            {"p10_pct": -6.4725, "p50_pct": 0.3254, "p90_pct": 8.8205, "std_pct": 6.3368, "share_up_pct": 53.0612, "horizon_days": 5.0})
PX = item("DGKC-PXCTX-2026-06-15-20D", "price", "DGKC price context over the last 20 trading days: close 221.05 PKR on 2026-06-15; change +22.24% from the close of 2026-05-14; "
          "highest close 221.05 PKR; lowest close 174.64 PKR.", 221.05, {"close": 221.05, "change_pct": 22.2351, "high_close": 221.05, "low_close": 174.64})
KSE = item("MACRO-KSE100-2026-06-15", "macro", "KSE-100 Index (KSE100) close on 2026-06-15: 166,409.25 points, +2.69% vs previous close 162,044.91. Source: psx_dps.", 166409.25, ticker="MACRO")
RES = item("DGKC-RESULT-2026-06-15-X-UNCONSOLIDATED-1", "filing", "DGKC announced results: profit after taxation Rs 58,513.345 million, earnings per share Rs 13.60. Dividend 50%.", 13.6,
           {"eps": 13.6, "profit_after_tax_mn": 58513.345, "profit_before_tax_mn": 87988.861, "dividend_cash_pct": 50.0})
BRENT = item("MACRO-BRENT-2026-06-05", "macro", "Brent crude oil spot price on 2026-06-05: 97.29 USD per barrel.", 97.29, ticker="MACRO")


def statuses(text, *items):
    return [(r.number.raw, r.status, r.quantity.key if r.quantity else None) for r in check_roles(text, list(items))]


# --- verified: the number is the field its words name -----------------------------------------------------------------

@pytest.mark.parametrize("text,key", [
    ("The 1-day return was +7.14%.", "ret_1d"), ("a 5-day return of +14.15%", "ret_5d"), ("The five-day gain is 14.15%.", "ret_5d"),
    ("The 20-day return is +22.75%", "ret_20d"), ("RSI(14) is 71.4, overbought", "rsi"), ("RSI stands at 71.4", "rsi"),
    ("The volume z-score is +3.02", "volume_z"), ("a z-score of 3.02 on volume", "volume_z"), ("The stock is +57.61% above its 52-week low", "dist_52w_low"),
    ("It is 19.84% below its 52-week high", "dist_52w_high"), ("20-day volatility of 2.93%", "vol_20d"), ("ATR(14) is 8.29 PKR", "atr"),
    ("It trades +15.17% above its 20-day SMA", "sma_20"), ("and +19.48% above its 50-day SMA", "sma_50"), ("an overnight gap of +9.01%", "gap"),
])
def test_a_number_equal_to_the_field_its_words_name_is_verified(text, key):
    out = statuses(text, IND)
    assert out and out[-1][1] == "verified" and out[-1][2] == key, out


@pytest.mark.parametrize("text,key", [
    ("the 10th percentile is -6.47%", "p10"), ("a 90th-percentile upside of +8.82%", "p90"), ("a median 5-day move of only +0.33%", "median"),
    ("a standard deviation of 6.34%", "std"), ("53.1% of windows were up", "share_up"), ("up-moves occur in 53.1% of windows", "share_up"),
    ("the share of up windows is 53.1%", "share_up"),
])
def test_base_rate_quantities(text, key):
    out = statuses(text, BASE)
    assert out[-1][1] == "verified" and out[-1][2] == key, out


def test_price_context_filing_and_market_quantities():
    assert statuses("its 20-day low of 174.64 PKR", PX)[-1][1:] == ("verified", "pxctx_low")
    assert statuses("the highest close was 221.05 PKR", PX)[-1][1:] == ("verified", "pxctx_high")
    assert statuses("EPS of 13.60 PKR", RES)[-1][1:] == ("verified", "eps")
    assert statuses("a 50% cash dividend", RES)[-1][1:] == ("verified", "dividend")
    assert statuses("profit after taxation of Rs 58.513 billion", RES)[-1][1:] == ("verified", "pat")          # the field is in millions: also read x 1,000,000
    assert statuses("The broader market (KSE-100) rose +2.69% on the day", KSE)[-1][1:] == ("verified", "kse100_change")
    assert statuses("the KSE-100 closed at 166,409.25 points", KSE)[-1][1:] == ("verified", "kse100_level")      # no % sign: the level, not the change
    assert statuses("Brent crude was priced at 97.29 USD", BRENT)[-1][1:] == ("verified", "brent")


# --- mismatch: right numbers in the wrong place -----------------------------------------------------------------------

@pytest.mark.parametrize("text,key,other", [
    ("a 5-day return of +7.14%", "ret_5d", "1-day return"), ("The 1-day return was +14.15%.", "ret_1d", "5-day return"),
    ("RSI(14) is 3.02", "rsi", "volume z-score"), ("The volume z-score is 71.4", "volume_z", "RSI"),
    ("The stock is 19.84% above its 52-week low", "dist_52w_low", "52-week high"), ("It is 57.61% below its 52-week high", "dist_52w_high", "52-week low"),
    ("20-day volatility of 8.29%", "vol_20d", "ATR"), ("It trades +19.48% above its 20-day SMA", "sma_20", "50-day SMA"),
])
def test_a_right_number_in_the_wrong_place_is_a_mismatch_and_says_what_it_equals(text, key, other):
    (r,) = [r for r in check_roles(text, [IND]) if r.status == "mismatch"]
    assert r.quantity.key == key and other in r.reason and "the cited evidence has" in r.reason
    assert statuses(text, IND)[-1][1] == "mismatch"


def test_base_rate_swaps_are_mismatches_too():
    assert statuses("the 90th percentile is -6.47%", BASE)[-1][1] == "mismatch"
    assert statuses("the 10th percentile is +8.82%", BASE)[-1][1] == "mismatch"
    assert statuses("a median of 6.34% and a standard deviation of 0.33%", BASE) == [("6.34%", "mismatch", "median"), ("0.33%", "mismatch", "std")]
    assert statuses("a 50% EPS", RES)[-1][1] == "mismatch"
    assert statuses("the KSE-100 closed at +2.69 points", KSE)[-1][1] in ("mismatch", "unknown")   # no % sign: the level quantity, which the change is not


def test_a_number_that_matches_no_field_at_all_is_left_to_the_plain_number_check():
    assert check_roles("a 5-day return of +99.99%", [IND]) == []                       # `number_mismatch` fails it; the role check does not count it twice
    assert [r.status for r in check_roles("a 5-day return of +99.99%", [IND], skip_unmatched=False)] == ["mismatch"]


# --- unknown and unverifiable are not passes --------------------------------------------------------------------------

def test_a_number_with_no_quantity_word_is_role_unknown_not_a_pass():
    (r,) = check_roles("The stock closed higher by 14.15% over the same span.", [IND])
    assert r.status == "unknown" and r.quantity is None and "14.15" in r.context and "role unknown" in r.reason
    (r,) = check_roles("a reversal of the recent +14.15% gain is within one-standard-deviation probability", [IND, BASE])
    assert r.status == "unknown"                                    # the phrase 'standard deviation' is too far and has words between: not attached


def test_a_quantity_no_cited_item_holds_is_unverifiable_not_a_pass():
    (r,) = check_roles("the 90th percentile is +8.82%", [IND, BASE.model_copy(update={"id": "DGKC-NOTE-1", "values": {"p90_pct": 8.82}})])
    assert r.status == "unverifiable" and "no cited item holds" in r.reason                    # the item id is not a base-rate id: the table does not know the field there
    (r,) = check_roles("RSI is 71.4", [BASE.model_copy(update={"text": "base rate 71.4", "values": {"p10_pct": 71.4}})])
    assert r.status == "unverifiable"


# --- the attachment rules ------------------------------------------------------------------------------------------------

def test_each_number_takes_its_own_phrase_not_a_neighbours():
    out = statuses("a 1-day return of +7.14%, a 5-day return of +14.15%, and it trades +15.17% above its 20-day SMA", IND)
    assert out == [("+7.14%", "verified", "ret_1d"), ("+14.15%", "verified", "ret_5d"), ("+15.17%", "verified", "sma_20")]
    out = statuses("price trades 15.17% below its 20-day SMA and 19.48% below its 50-day SMA", IND)
    assert [o[2] for o in out] == ["sma_20", "sma_50"]                                              # 'and' ends the first phrase's reach
    out = statuses("RSI is 71.4, and the volume z-score is +3.02", IND)
    assert out == [("71.4", "verified", "rsi"), ("+3.02", "verified", "volume_z")]


def test_a_clause_boundary_or_another_number_blocks_an_attachment():
    assert statuses("RSI was weak. The next figure, 3.02, is noted", IND) == [("3.02", "unknown", None)]       # a full stop and a comma lie between
    assert statuses("RSI of 71.4 and 3.02", IND)[1][1] == "unknown"                                         # another number lies between RSI and 3.02
    far = "The RSI indicator for this particular company over this particular recent period reads 71.4"
    assert statuses(far, IND) == [("71.4", "unknown", None)]                                                  # more than 40 characters away


def test_digits_inside_a_phrase_are_not_claim_numbers():
    assert statuses("The 52-week low distance is +57.61%", IND) == [("+57.61%", "verified", "dist_52w_low")]
    assert [h.text for h in find_hits("ATR(14) and the 20-day return minus KSE-100")] == ["ATR(14)", "20-day return minus KSE-100"]          # the longest phrase wins


def test_durations_and_dates_are_not_numbers_here():
    assert statuses("As of 2026-06-15 the 5-day return over 5 trading days was +14.15%", IND) == [("+14.15%", "verified", "ret_5d")]


def test_the_percent_sign_picks_between_a_level_and_a_change():
    assert BY_KEY["kse100_level"].percent is False and BY_KEY["kse100_change"].percent is True
    assert statuses("KSE-100 at 166,409.25 and +2.69% vs the day before", KSE)[0][2] == "kse100_level"


def test_sign_and_rounding_follow_the_plain_number_rules():
    assert statuses("a 5-day return of 14.15%", IND)[0][1] == "verified"                                    # unsigned against a signed field: allowed, as in the plain check
    assert statuses("a 5-day return of +14.1%", IND)[0][1] == "verified"                                    # rounding to the claim's own precision
    assert statuses("a 5-day return of +7.14%", IND)[0][1] == "mismatch"                                    # a number that is another field of the item
    assert statuses("a 5-day return of +14.5%", IND) == []                                                  # a number that is no field at all: the plain check fails it


def test_every_alias_has_phrases_and_bindings_and_its_fields_exist_in_the_real_items():
    assert len({q.key for q in ALIASES}) == len(ALIASES)
    for q in ALIASES:
        assert q.phrases and q.bindings and q.label, q.key
    held = {q.key for q in ALIASES if quantity_values(q, [IND, BASE, PX, KSE, RES, BRENT])}
    assert {"ret_1d", "ret_5d", "ret_20d", "rsi", "volume_z", "dist_52w_low", "p90", "eps", "dividend", "median", "std", "share_up", "brent", "kse100_change"} <= held
