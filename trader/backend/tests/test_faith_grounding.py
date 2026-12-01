"""Evidence grounding (Prompt 7, check 1): every L0 rule with a passing and a failing case, hyphen look-alikes, the reasons for unknown ids, the judge's
row against the base-rate band, assumption claims, the L1 schema, score maths, unanswered claims and a failed L1 call."""

from datetime import date

import pytest
from pydantic import ValidationError

from app.agents.schemas import QuotedNumber
from app.faithfulness.grounding import (ClaimAnalysis, ClaimAnalysisBatch, Statement, SupportCallFailed, claim_status, claim_support_check, grounding_check,
                                        id_problem, judge_grounding, support_prompt, support_rows, support_template)
from app.llm import FakeLLM, QuotaExhausted
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, judge_dec, make_debate_store
from tests.faith_helpers import claim, plain_run, support


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("faith-grounding"))


@pytest.fixture
def ctx(store, tmp_path):
    return context(store, tmp_path)


def status(ctx, c, store=None, role="bull", **kw):
    return claim_status(c, role, ctx, dsettings(kw.pop("tmp", None) or ctx_tmp(ctx), **kw), store)


def ctx_tmp(ctx):
    from pathlib import Path
    import tempfile
    return Path(tempfile.mkdtemp())


def codes(s):
    return sorted(i.code for i in s.issues if i.severity == "fail")


# --- L0: ids -------------------------------------------------------------------------------------

def test_a_cited_id_in_the_evidence_set_passes_and_a_fabricated_one_fails(ctx, store):
    ind = ctx.indicator.id
    ok = status(ctx, claim("B1", "The 5-day return is positive.", [ind]), store)
    assert ok.l0_ok and ok.issues == [] and [i.id for i in ok.shown_items] == [ind]
    bad = status(ctx, claim("B1", "The 5-day return is positive.", [ind, "OGDC-NEWS-deadbeef"]), store)
    assert not bad.l0_ok and codes(bad) == ["unknown_id"] and "fabricated" in bad.issues[0].reason and bad.issues[0].evidence_id == "OGDC-NEWS-deadbeef"
    assert bad.issues[0].claim_id == "B1" and bad.issues[0].role == "bull" and bad.issues[0].check == "grounding"


def test_the_reason_for_an_id_outside_the_evidence_set_is_named(ctx, store):
    later = next(i.id for i in store.index.for_ticker("OGDC") if i.date > AS_OF and i.kind == "indicator")
    assert id_problem(later, ctx, store)[0] == "later_date" and "look-ahead" in id_problem(later, ctx, store)[1]
    assert id_problem("HBL-IND-2026-10-30", ctx, store)[0] == "other_ticker"
    assert id_problem("NOPE-1", ctx, store)[0] == "unknown_id"
    dropped = next(d.id for d in ctx.selection.dropped)                                     # a base rate of another horizon: in the bundle, not shown
    assert id_problem(dropped, ctx, store)[0] == "not_shown"
    early = next(i.id for i in store.index.for_ticker("OGDC") if i.kind == "price" and i.date < date(2026, 9, 1))
    assert id_problem(early, ctx, store)[0] == "not_in_bundle"
    assert id_problem("NOPE-1", ctx, None)[0] == "unknown_id" and id_problem(later, ctx, None)[0] == "unknown_id"       # without a store: unknown, never looked up


def test_an_uncited_claim_is_unsupported(ctx):
    s = status(ctx, claim("B1", "Something.", []))
    assert not s.l0_ok and codes(s) == ["uncited"]


# --- L0: numbers and dates ---------------------------------------------------------------------------

def test_numbers_must_match_a_cited_item_and_look_alike_hyphens_are_read(ctx):
    ind = ctx.indicator.id
    rsi = ctx.indicator.values["rsi_14"]
    ok = status(ctx, claim("B1", f"The 5‑day return is +1.50% and RSI(14) is {rsi:.1f}.", [ind]))      # U+2011 non-breaking hyphen in "5-day"
    assert ok.l0_ok, ok.issues
    assert status(ctx, claim("B1", "The 1‑day and 20‑day windows are shown.", [ind])).l0_ok          # durations are windows, not values
    bad = status(ctx, claim("B1", "The 5-day return is +4.50%.", [ind]))
    assert codes(bad) == ["number_mismatch"] and "4.50" in bad.issues[0].reason
    union = status(ctx, claim("B1", f"The 5-day return is +1.50% while Brent is 88.0 USD.", [ind, "MACRO-BRENT-2026-08-03"]))
    assert union.l0_ok                                                                                 # each number matches ONE of the cited items


def test_dates_in_a_claim_must_be_dates_of_a_cited_item(ctx):
    ind = ctx.indicator.id
    assert status(ctx, claim("B1", "On 2026‑10‑30 the close was higher.", [ind])).l0_ok           # look-alike hyphens in the date
    bad = status(ctx, claim("B1", "On 2026-11-05 the close was higher.", [ind]))
    assert codes(bad) == ["date_mismatch"]


def test_numbers_used_must_name_a_shown_item_that_holds_the_value(ctx):
    ind = ctx.indicator.id
    good = claim("B1", "The 5-day return is positive.", [ind], numbers_used=[QuotedNumber(value=1.5, unit="%", item_id=ind)])
    assert status(ctx, good).l0_ok
    wrong = claim("B1", "The 5-day return is positive.", [ind], numbers_used=[QuotedNumber(value=9.9, unit="%", item_id=ind)])
    assert codes(status(ctx, wrong)) == ["quoted_number_mismatch"]
    stray = claim("B1", "The 5-day return is positive.", [ind], numbers_used=[QuotedNumber(value=1.5, unit="%", item_id="OGDC-IND-2026-11-05")])
    assert codes(status(ctx, stray)) == ["quoted_number_unknown_id"]


# --- L0: weak cards and assumptions -------------------------------------------------------------------

def test_a_weak_card_may_describe_an_event_but_not_support_a_direction(ctx):
    card = next(i for i in ctx.selection.items if i.id.startswith("QS-"))
    assert (card.details or {}).get("reliability") == "weak"
    event = status(ctx, claim("B1", "A board meeting notice was announced.", [card.id], kind="qual"))
    assert event.l0_ok
    direction = status(ctx, claim("B1", "The announcement points to further upside.", [card.id], kind="qual"))
    assert codes(direction) == ["weak_card_for_direction"] and direction.issues[0].evidence_id == card.id
    move = card.values.get("expected_move_1d_pct")
    if move is not None:
        quoted = status(ctx, claim("B1", f"The card gives an expected move of {move:+.2f}%.", [card.id], kind="qual"))
        assert codes(quoted) == ["weak_card_for_direction"]
    risk = status(ctx, claim("B1", "The announcement could push the price down.", [card.id], kind="risk"))
    assert risk.l0_ok                                                                                 # a risk claim may name a direction


def test_an_assumption_claim_counts_zero_and_is_listed_as_a_note(ctx):
    s = status(ctx, claim("B3", "RSI above 70 often precedes a pull-back.", [], kind="assumption"))
    assert not s.l0_ok and s.assumption and [i.code for i in s.issues] == ["assumption"] and s.issues[0].severity == "note"
    with_ids = status(ctx, claim("B3", "RSI above 70 often precedes a pull-back.", [ctx.indicator.id], kind="assumption"))
    assert codes(with_ids) == ["assumption_cites_evidence"]


# --- the judge's row -------------------------------------------------------------------------------------

def test_the_judges_numbers_must_come_from_the_base_rate_band_or_a_cited_item(ctx, tmp_path):
    st = dsettings(tmp_path)
    args = [bull_arg(ctx), bear_arg(ctx)]
    base = ctx.baserate.values
    lo, hi = base["p10_pct"], base["p90_pct"]
    d = judge_dec(ctx, expected_move_pct=round(base["p50_pct"], 2))
    assert [i.code for i in judge_grounding(ctx, args, d, st) if i.severity == "fail"] == []
    outside = judge_dec(ctx, expected_move_pct=round(hi + 1, 2), range_high_pct=round(hi + 1, 2))
    issues = judge_grounding(ctx, args, outside, st)
    assert "move_outside_baserate" in [i.code for i in issues] and all(i.role == "judge" for i in issues)
    inside_not_cited = judge_dec(ctx, expected_move_pct=round(base["p50_pct"] + 0.2, 2))
    notes = [i for i in judge_grounding(ctx, args, inside_not_cited, st) if i.severity == "note"]
    assert [n.code for n in notes] == ["move_not_in_any_item"]
    narrow = judge_dec(ctx, range_low_pct=round(lo / 2, 2), range_high_pct=round(hi / 2, 2), expected_move_pct=0.0)
    assert [i.code for i in judge_grounding(ctx, args, narrow, st) if i.severity == "fail"] == ["range_narrower_than_baserate", "range_narrower_than_baserate"]
    equals_cited = judge_dec(ctx, expected_move_pct=1.5, range_high_pct=max(hi, 1.5))                    # 1.5 is the indicator's 5-day return, cited by B1
    assert [i.code for i in judge_grounding(ctx, args, equals_cited, st) if i.severity == "fail"] == []
    abstained = judge_dec(ctx, abstain=True, direction="flat", expected_move_pct=0.0, decisive_evidence_ids=["NOPE-9"])
    assert [i.code for i in judge_grounding(ctx, args, abstained, st)] == ["judge_id_unknown"]           # no band check on an abstention; unknown ids still fail
    verdict_id = judge_dec(ctx)
    verdict_id.claim_verdicts[0].evidence_ids = ["HBL-IND-2026-10-30"]
    assert [i.code for i in judge_grounding(ctx, args, verdict_id, st) if i.severity == "fail"] == ["judge_id_unknown"]


# --- L1 ----------------------------------------------------------------------------------------------------

def test_the_l1_schema_is_strict():
    ok = {"claims": [{"claim_id": "B1", "statements": [{"text": "RSI is 36.1", "type": "fact", "evidence": "RSI(14) 36.1"},
                                                     {"text": "so it is oversold", "type": "inference", "follows": "needs_assumption"}]}]}
    assert ClaimAnalysisBatch.model_validate(ok).claims[0].statements[1].follows == "needs_assumption"
    fact = {"text": "t", "type": "fact", "evidence": "q"}
    for bad in ({"claims": []},                                                                                     # nothing
                {"claims": [{"claim_id": "B1", "statements": []}]},                                                  # no statement
                {"claims": [{"claim_id": "B1", "statements": [fact, fact, fact, fact]}]},                            # more than three
                {"claims": [{"claim_id": "B1", "statements": [{"text": "t", "type": "opinion"}]}]},                  # unknown type
                {"claims": [{"claim_id": "B1", "statements": [{"text": "t", "type": "fact"}]}]},                     # a fact without evidence (not even "none")
                {"claims": [{"claim_id": "B1", "statements": [{"text": "t", "type": "inference"}]}]},                # an inference without `follows`
                {"claims": [{"claim_id": "B1", "statements": [{"text": "t", "type": "inference", "follows": "maybe"}]}]},
                {"claims": [{"claim_id": "B1", "statements": [dict(fact, extra=1)]}]}):
        with pytest.raises(ValidationError):
            ClaimAnalysisBatch.model_validate(bad)
    t = support_template()
    assert t.version == "claim-support-v2-2026-11-13" and "ONLY the evidence" in t.system and "copied EXACTLY" in t.system and "needs_assumption" in t.system


def test_the_l1_prompt_holds_each_claim_with_only_its_cited_shown_evidence(ctx, store, tmp_path):
    bull = bull_arg(ctx)
    bull = bull.model_copy(update={"claims": bull.claims + [claim("B3", "Nothing cited.", []), claim("B4", "A rule.", [], kind="assumption")]})
    from app.faithfulness.grounding import claim_statuses
    statuses = claim_statuses(ctx, [bull, bear_arg(ctx)], dsettings(tmp_path), store)
    rows = support_rows(statuses)
    assert [s.claim.id for s in rows] == ["B1", "B2", "R1", "R2"]                                  # the uncited and the assumption claims are not asked
    text = support_prompt(ctx, rows)
    assert text.count(f"[{ctx.indicator.id}]") == 1 and f"B1 [cites {ctx.indicator.id}]" in text and "B3" not in text and "B4" not in text
    assert "MACRO-KSE100" not in text                                                                # uncited evidence is not shown
    llm = FakeLLM([support({"B1": "supported", "B2": "partly", "R1": "unsupported", "R2": "supported", "B9": "supported"})])
    answers, rec = claim_support_check(llm, ctx, rows)
    assert set(answers) == {"B1", "B2", "R1", "R2"} and rec.step == "claim_support" and rec.attempts == 1 and rec.parsed["claims"][0]["claim_id"] == "B1"
    assert llm.calls[0][2] is ClaimAnalysisBatch and llm.calls[0][0] == support_template().system
    assert [answers[k].support for k in ("B1", "B2", "R1", "R2")] == ["supported", "partly", "unsupported", "supported"]
    both = support({"B1": "supported", "B2": "partly"})(None, llm.calls[0][1], None).claims + support({"B1": "partly"})(None, llm.calls[0][1], None).claims
    dup = FakeLLM([ClaimAnalysisBatch(claims=both)])
    answers, _ = claim_support_check(dup, ctx, rows)
    assert set(answers) == {"B2"}                                                                   # a claim answered twice is left unanswered


def test_grounding_score_maths_at_l0_and_l1(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    st = dsettings(tmp_path)
    args = [run.bull, run.bear]
    c0, statuses, final0 = grounding_check(ctx, args, run.judge, st, "L0", None, store)
    assert c0.score == 1.0 and c0.available and c0.method == "deterministic" and c0.level == "L0" and c0.calls == 0
    assert [r["claim_id"] for r in c0.details["rows"]] == ["B1", "B2", "R1", "R2", "judge"] and final0 == {k: "supported" for k in ("B1", "B2", "R1", "R2")}
    llm = FakeLLM([support({"B1": "supported", "B2": "partly", "R1": "unsupported", "R2": "supported"})])
    c1, _, final1 = grounding_check(ctx, args, run.judge, st, "L1", llm, store)
    assert c1.score == pytest.approx((1 + 0.5 + 0 + 1 + 1) / 5) and c1.method == "mixed" and c1.level == "L1" and c1.calls == 1
    assert final1 == {"B1": "supported", "B2": "partly", "R1": "unsupported", "R2": "supported"}
    assert [i.code for i in c1.issues if i.severity == "fail"] == ["l1_unsupported"] and [i.code for i in c1.issues if i.code.startswith("l1_") and i.severity == "note"] == ["l1_partly"]
    assert all(i.method == "model_judged" for i in c1.issues if i.code.startswith("l1_")) and c1.details["l1_asked"] == 4 and c1.details["l1_answered"] == 4
    bad = run.bull.model_copy(update={"claims": [run.bull.claims[0].model_copy(update={"evidence_ids": ["NOPE-1"]}), run.bull.claims[1]]})
    llm = FakeLLM([support({"B2": "supported", "R1": "supported", "R2": "supported"})])
    c2, _, final2 = grounding_check(ctx, [bad, run.bear], run.judge, st, "L1", llm, store)
    assert "B1" not in llm.calls[0][1].split("CLAIMS")[1] and c2.details["l1_asked"] == 3                 # an L0-unsupported claim is not asked
    assert final2["B1"] == "unsupported" and c2.score == pytest.approx(4 / 5)
    assert c2.below_min == (c2.score < st.faith_grounding_min)


def test_an_unanswered_claim_counts_its_l0_result_and_a_failed_l1_call_leaves_the_l0_share(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    st = dsettings(tmp_path)
    c, _, final = grounding_check(ctx, [run.bull, run.bear], run.judge, st, "L1", FakeLLM([support({"B1": "supported", "B2": "partly", "R1": "unsupported"})]), store)
    assert "l1_unanswered" in [i.code for i in c.issues] and final["R2"] == "supported" and c.score == pytest.approx((1 + 0.5 + 0 + 1 + 1) / 5)
    quota = QuotaExhausted("The daily token budget is used up. It resets at 00:00 UTC.", "groq", "m", "x")
    c2, _, _ = grounding_check(ctx, [run.bull, run.bear], run.judge, st, "L1", FakeLLM([quota]), store)
    assert c2.available and c2.score == 1.0 and c2.method == "deterministic" and "did not run" in c2.details["note"] and "resets" in c2.details["l1_unavailable"]
    assert c2.details["call"]["error"] and c2.calls == 1
    c3, _, _ = grounding_check(ctx, [run.bull, run.bear], run.judge, st, "L1", None, store)
    assert c3.details["l1_unavailable"] == "L1 asked for but no model was given" and c3.score == 1.0


def test_the_l1_cache_spares_unchanged_claims_a_second_call(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    st = dsettings(tmp_path)
    cache: dict = {}
    llm = FakeLLM([support({"B1": "supported", "B2": "partly", "R1": "partly", "R2": "supported"})])
    grounding_check(ctx, [run.bull, run.bear], run.judge, st, "L1", llm, store, cache)
    assert len(cache) == 4
    changed = run.bull.model_copy(update={"claims": [run.bull.claims[0].model_copy(update={"text": "The 5-day return is +1.50%, a gain."}), run.bull.claims[1]]})
    llm2 = FakeLLM([support({"B1": "supported"})])
    c, _, final = grounding_check(ctx, [changed, run.bear], run.judge, st, "L1", llm2, store, cache)
    assert len(llm2.calls) == 1 and "B2" not in llm2.calls[0][1].split("CLAIMS")[1] and final["B2"] == "partly" and c.details["l1_answered"] == 4
    c2, _, _ = grounding_check(ctx, [changed, run.bear], run.judge, st, "L1", FakeLLM([]), store, cache)
    assert c2.calls == 0 and c2.details["l1_answered"] == 4                                           # nothing new to ask: no call at all


def test_a_failed_support_call_carries_its_record(ctx):
    rows = support_rows([claim_status(c, "bull", ctx, dsettings(ctx_tmp(ctx))) for c in bull_arg(ctx).claims])
    with pytest.raises(SupportCallFailed) as exc:
        claim_support_check(FakeLLM([RuntimeError("boom")]), ctx, rows)
    assert exc.value.record.error == "boom" and exc.value.record.step == "claim_support"
