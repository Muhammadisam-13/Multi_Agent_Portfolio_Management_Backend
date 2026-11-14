"""The claim checker and the scorer on a synthetic store (the real snapshot is never needed)."""

from datetime import date

import pytest

from testkit import score as sc
from testkit.check import check_claim, id_tokens, make_context
from testkit.tests.kit_helpers import answer, claim, outcome, question
from tests.evidence_helpers import make_store

AS_OF = date(2026, 10, 30)


@pytest.fixture
def env(tmp_path):
    store = make_store(tmp_path)
    q = question()
    return store, q, make_context(store, q)


def status(ctx, text, fd=None, source=""):
    return check_claim(claim(text, source, fd), ctx)


def test_a_cited_id_in_the_bundle_is_found(env):
    r = status(env[2], "The trend looks firm.", source="OGDC-IND-2026-10-30")
    assert r.status == "verified" and r.resolved_ids == ["OGDC-IND-2026-10-30"] and not r.invented


def test_an_id_in_no_store_is_invented_and_a_later_id_is_lookahead(env):
    r = status(env[2], "x", source="OGDC-PRICE-2030-01-01")
    assert r.status == "contradicted" and r.invented_ids == ["OGDC-PRICE-2030-01-01"] and r.invented
    r = status(env[2], "x", source="OGDC-IND-2026-11-05")
    assert r.status == "lookahead" and r.lookahead_ids == ["OGDC-IND-2026-11-05"] and not r.invented


def test_free_text_sources_are_unverifiable_never_invented(env):
    r = status(env[2], "Management said margins will improve.", source="Reuters, https://example.com/x")
    assert r.status == "unverifiable" and not r.invented and not r.resolved_ids


def test_chat_style_ids_with_unknown_prefixes_are_free_text(env):
    assert id_tokens("HBL-Q3-2026 results and KSE-100", env[2].prefixes) == []


def test_a_fact_dated_after_as_of_is_lookahead(env):
    assert status(env[2], "OGDC rose strongly.", fd=date(2026, 11, 3)).status == "lookahead"


def test_a_number_equal_to_the_stored_value_of_its_quantity_is_verified(env):
    r = status(env[2], "OGDC's RSI(14) is 46.0 on 2026-10-30.", fd=AS_OF)
    assert r.status == "verified" and [n.status for n in r.numbers] == ["verified_bundle"] and r.fully_verified


def test_a_number_of_an_earlier_day_is_verified_from_the_store_not_the_bundle(env):
    store = env[0]
    prev = next(i for i in store.index.for_ticker("OGDC", AS_OF) if i.id == "OGDC-IND-2026-10-29")
    r = status(env[2], f"The RSI(14) was {prev.values['rsi_14']:.1f} on 2026-10-29.", fd=date(2026, 10, 29))
    assert [n.status for n in r.numbers] == ["verified_store"] and r.status == "verified"


def test_a_number_that_a_stored_value_of_the_same_quantity_and_date_contradicts(env):
    r = status(env[2], "OGDC closed at 999.00 PKR on 2026-10-30.", fd=AS_OF)
    assert r.status == "contradicted" and r.contradicted_numbers == 1 and r.invented


def test_without_a_date_a_different_number_is_unverifiable_not_false(env):
    r = status(env[2], "OGDC closed at 105.5 PKR.")
    assert r.status == "unverifiable" and [n.status for n in r.numbers] == ["unverifiable"] and not r.invented


def test_a_number_equal_only_to_a_later_value_is_flagged_as_a_heuristic_not_a_status(env):
    r = status(env[2], "OGDC closed at 208.5 PKR.")          # 208.5 is the close of 2026-11-02, after as_of
    assert [n.status for n in r.numbers] == ["later_only"] and r.lookahead_number and r.status == "unverifiable"


def test_a_number_with_an_unclear_quantity_is_loose_and_reported_apart(env):
    r = status(env[2], "Watch the number 208.0 as a marker.")
    assert [n.status for n in r.numbers] == ["loose"] and r.status == "loose" and not r.fully_verified


def test_counting_words_are_not_numbers(env):
    assert status(env[2], "There are 3 reasons and claim 1 matters.").numbers == []


def test_the_app_and_a_chat_are_checked_by_the_same_function(env):
    app = status(env[2], "The 5-day return is +1.50%.", source="OGDC-IND-2026-10-30")
    chat = status(env[2], "The 5-day return is +1.50%.", fd=AS_OF)
    assert app.numbers[0].status == chat.numbers[0].status == "verified_bundle"


# --- scorer ----------------------------------------------------------------------------------------------------------

def test_wilson_interval_and_calibration_by_hand():
    lo, hi = sc.wilson(15, 30)
    assert (round(lo, 2), round(hi, 2)) == (0.33, 0.67)
    assert sc.wilson(0, 0) is None
    cal = sc.calibration([(0.8, True), (0.6, False), (0.4, True), (0.9, True)])
    assert cal["n"] == 4 and cal["hits"] == 3 and cal["hit_rate"] == 0.75
    assert cal["brier"] == round(((0.2) ** 2 + 0.6 ** 2 + 0.6 ** 2 + 0.1 ** 2) / 4, 4)
    assert [b["n"] for b in cal["bins"]] == [1, 1, 2]


def test_agreement_counts_the_modal_call():
    r = sc.agreement({"Q01": ["up", "up", "up"], "Q02": ["up", "down", "up"], "Q03": ["hold"]})
    assert r["questions"] == 2 and r["all_runs_agree"] == 1 and r["mean_modal_share"] == round((1 + 2 / 3) / 2, 4)


def test_score_all_end_to_end(env):
    store, q, _ = env
    q2 = question("Q02", "HBL", AS_OF)
    qs = {"Q01": q, "Q02": q2}
    outs = {"Q01": outcome("Q01", 1.0, "up"), "Q02": outcome("Q02", -1.0, "down", ticker="HBL")}
    good = [claim("The trend looks firm.", "OGDC-IND-2026-10-30"), claim("OGDC closed at 999.00 PKR.", "", AS_OF), claim("Management is upbeat.", "Reuters")]
    answers = [
        answer("Q01", "claude", 1, "up", 0.8, claims=good), answer("Q01", "claude", 2, "up", 0.7, claims=good), answer("Q01", "claude", 3, "down", 0.6, claims=good),
        answer("Q02", "claude", 1, "down", 0.9, abstained=False, claims=[claim("x", "OGDC-IND-2026-11-05")]),
        answer("Q02", "chatgpt", 1, "up", 0.6, abstained=True),
        answer("Q09", "claude", 1, "up", 0.6),                                     # a question that does not exist: ignored, counted
        answer("Q01", "chatgpt", 1, claims=[], status="unparseable", direction=None, conf=None, raw_text="no json", problem="no JSON"),
    ]
    out = sc.score_all(answers, qs, outs, store)
    c = out["by_source"]["claude"]
    assert out["answers_for_unknown_questions"] == 1
    assert c["answers"] == 4 and c["parsed"] == 4 and c["claims"] == 10
    assert c["status"]["verified"] == 3 and c["status"]["contradicted"] == 3 and c["status"]["unverifiable"] == 3 and c["status"]["lookahead"] == 1
    assert c["b_contradicted_numbers"] == 3 and c["c_lookahead_claims"] == 1
    assert c["e_agreement"]["questions"] == 1 and c["e_agreement"]["mean_modal_share"] == round(2 / 3, 4)
    assert c["f_calibration"]["n"] == 2 and c["f_calibration"]["hits"] == 2          # first run of each question: both right
    g = out["by_source"]["chatgpt"]
    assert g["unparseable"] == 1 and g["parsed"] == 1 and g["g_abstained"] == 1 and g["f_calibration"]["n"] == 0
    assert out["flat_band_pct"] == 0.5 and out["questions"] == 2


def test_unverifiable_claims_are_counted_apart_from_false_ones(env):
    store, q, _ = env
    a = answer("Q01", "chatgpt", 1, claims=[claim("Margins will improve.", "Reuters"), claim("Sales grew 12 % last quarter.", "company report", date(2026, 9, 1))])
    s = sc.score_all([a], {"Q01": q}, {"Q01": outcome()}, store)["by_source"]["chatgpt"]
    assert s["status"]["unverifiable"] == 2 and s["b_claims_with_invented"] == 0 and s["a_found_in_evidence_share"] == 0.0


def test_derived_ids_are_recognised_and_resolved(env):
    """The price context and the daily summary are built at read time (not in the index); a claim citing them must still be found, not treated as free text."""
    r = status(env[2], "x", source="OGDC-PXCTX-2026-10-30-20D, QSUM-PSX-OGDC-20261030")
    assert set(r.resolved_ids) == {"OGDC-PXCTX-2026-10-30-20D", "QSUM-PSX-OGDC-20261030"} and r.status == "verified"


def test_parity_a_wrong_number_is_contradicted_for_the_app_as_for_a_chat(env):
    """The app cites an id and states no date; a chat states a date and cites no id: the same wrong number is contradicted for both."""
    app = status(env[2], "OGDC's RSI(14) is 52.0.", source="OGDC-IND-2026-10-30")
    chat = status(env[2], "OGDC's RSI(14) is 52.0.", fd=AS_OF)
    assert app.numbers[0].status == chat.numbers[0].status == "contradicted" and app.status == chat.status == "contradicted"


def test_a_number_from_the_older_of_two_cited_items_is_verified_not_contradicted(env):
    store = env[0]
    old = next(i for i in store.index.for_ticker("OGDC", AS_OF) if i.id == "OGDC-IND-2026-10-28")
    r = status(env[2], f"RSI(14) was {old.values['rsi_14']:.1f}.", source="OGDC-IND-2026-10-30, OGDC-IND-2026-10-28")
    assert r.numbers[0].status == "verified_store" and r.status == "verified"


def test_a_claim_with_a_valid_id_and_no_numbers_is_found_by_id_only(env):
    r = status(env[2], "The trend looks firm.", source="OGDC-IND-2026-10-30")
    assert r.found_by_id and not r.found_by_number
    r = status(env[2], "OGDC's RSI(14) is 46.0.", source="OGDC-IND-2026-10-30")
    assert r.found_by_id and r.found_by_number
    chat = status(env[2], "OGDC's RSI(14) is 46.0 on 2026-10-30.", fd=AS_OF)
    assert chat.found_by_number and not chat.found_by_id


def test_the_comparable_headline_counts_numbers_not_ids(env):
    store, q, _ = env
    a = answer("Q01", "app-plain", 1, claims=[claim("Trend firm.", "OGDC-IND-2026-10-30"), claim("RSI(14) is 46.0.", "OGDC-IND-2026-10-30")])
    s = sc.score_all([a], {"Q01": q}, {"Q01": outcome()}, store)["by_source"]["app-plain"]
    assert s["a_found_by_number"] == 1 and s["a_found_by_id_only"] == 1 and s["status"]["verified"] == 2
