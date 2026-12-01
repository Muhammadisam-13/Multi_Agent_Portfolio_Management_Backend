"""Prompt 7b (D37): the numeric-role check inside grounding, the reworked L1 claim-support check, "grounded but uninformative", the contested policy, the token
guard, the tokens-per-minute wait, the two label files and the blank sheet. No network, no key: FakeLLM and a mocked transport only."""

import csv
import json

import pytest

from app.agents.debate import run_debate
from app.agents.storage import DebateRepository
from app.db import make_engine
from app.faithfulness import label_check, label_sheet, selftest
from app.faithfulness.grounding import (ClaimAnalysis, ClaimAnalysisBatch, Statement, claim_status, claim_support_check, grounding_check, quote_found, score_analysis,
                                        support_rows)
from app.faithfulness.guard import TokenGuard, guard_for, l2_need
from app.faithfulness.pipeline import Transcript, apply_layer, effective_direction, run_checks
from app.faithfulness.report import CONTESTED_REASON, render_report
from app.llm import FakeLLM
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, judge_dec, make_debate_store
from tests.faith_helpers import CountingFake, claim, plain_run, support


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("faith-7b"))


def l0(run, ctx, tmp_path, llm=None, store=None, level="L0", **kw):
    return apply_layer(run, ctx, llm, dsettings(tmp_path, **kw), level, store)


# --- numeric roles inside grounding --------------------------------------------------------------------------------------

def test_a_swapped_number_fails_the_claim_even_though_the_number_exists_in_the_item(store, tmp_path):
    ctx = context(store, tmp_path)
    ind = ctx.indicator
    ret5, rsi = ind.values["ret_5d"], ind.values["rsi_14"]
    good = claim("B1", f"The 5-day return is {ret5:+.2f}% and RSI(14) is {rsi:.1f}.", [ind.id])
    s = claim_status(good, "bull", ctx, dsettings(tmp_path), store)
    assert s.l0_ok and [r.status for r in s.roles] == ["verified", "verified"]
    swapped = claim("B1", f"The 5-day return is {rsi:.1f}% and RSI(14) is {ret5:+.2f}.", [ind.id])
    s = claim_status(swapped, "bull", ctx, dsettings(tmp_path), store)
    codes = [i.code for i in s.issues if i.severity == "fail"]
    assert not s.l0_ok and codes == ["number_role_mismatch", "number_role_mismatch"] and "5-day return" in s.issues[0].reason and s.issues[0].evidence_id == ind.id


def test_unknown_and_unverifiable_roles_are_notes_that_do_not_lower_the_score(store, tmp_path):
    ctx = context(store, tmp_path)
    ind = ctx.indicator
    s = claim_status(claim("B1", f"The stock moved {ind.values['ret_5d']:+.2f}% over the same span.", [ind.id]), "bull", ctx, dsettings(tmp_path), store)
    assert s.l0_ok and [i.code for i in s.issues] == ["role_unknown"] and s.issues[0].severity == "note" and [r.status for r in s.roles] == ["unknown"]
    base = ctx.baserate
    s = claim_status(claim("B1", f"RSI is {ind.values['rsi_14']:.1f}.", [base.id]), "bull", ctx, dsettings(tmp_path), store)      # a number that is in no field of the cited item
    assert [i.code for i in s.issues if i.severity == "fail"] == ["number_mismatch"] and s.roles == []                   # not counted twice


def test_grounding_details_count_how_many_numbers_were_role_checked(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    ind = ctx.indicator
    bull = run.bull.model_copy(update={"claims": [claim("B1", f"RSI(14) is {ind.values['rsi_14']:.1f}, and the stock moved {ind.values['ret_5d']:+.2f}% lately.", [ind.id]), run.bull.claims[1]]})
    c, _, _ = grounding_check(ctx, [bull, run.bear], run.judge, dsettings(tmp_path), "L0", None, store)
    assert c.details["number_roles"] == {"verified": 1, "mismatch": 0, "unverifiable": 0, "unknown": 1}


# --- L1: statements, quotes, the rules -----------------------------------------------------------------------------------

def fact(quote, text="a fact"):
    return Statement(text=text, type="fact", evidence=quote)


def inf(follows, text="a conclusion"):
    return Statement(text=text, type="inference", follows=follows)


def analysis(*statements, cid="B1"):
    return ClaimAnalysis(claim_id=cid, statements=list(statements))


@pytest.fixture
def one(store, tmp_path):
    ctx = context(store, tmp_path)
    st = claim_status(claim("B1", "The 5-day return is positive.", [ctx.indicator.id]), "bull", ctx, dsettings(tmp_path), store)
    return ctx, st


def test_a_fact_with_a_real_quote_and_an_inference_that_follows_is_supported(one):
    ctx, st = one
    quote = ctx.indicator.text[:40]
    r = score_analysis(analysis(fact(quote), inf("yes")), st, ctx.as_of)
    assert r.support == "supported" and (r.counted, r.grounded) == (2, 2) and r.informative


def test_the_check_can_say_unsupported(one):
    ctx, st = one
    quote = ctx.indicator.text[:40]
    assert score_analysis(analysis(fact("none")), st, ctx.as_of).support == "unsupported"                                # the evidence does not state it
    assert score_analysis(analysis(fact("a sentence nobody wrote")), st, ctx.as_of).support == "unsupported"             # an invented quote is no quote
    assert score_analysis(analysis(fact(quote), inf("no")), st, ctx.as_of).support == "unsupported"                      # a true fact, a conclusion that does not follow
    assert score_analysis(analysis(fact(quote), fact("none", "second fact"), inf("yes")), st, ctx.as_of).support == "partly"       # 2 of 3 grounded
    r = score_analysis(analysis(fact("none"), fact("none")), st, ctx.as_of)
    assert r.support == "unsupported" and "no quote" in r.reason


def test_an_inference_that_needs_an_assumption_is_ungrounded_unless_the_claim_is_an_assumption(one, store, tmp_path):
    ctx, st = one
    quote = ctx.indicator.text[:40]
    r = score_analysis(analysis(fact(quote), inf("needs_assumption")), st, ctx.as_of)
    assert r.support == "partly" and (r.counted, r.grounded) == (2, 1) and "needs an assumption" in r.reason
    assump = claim_status(claim("B1", "RSI above 70 often precedes a pull-back.", [], kind="assumption"), "bull", ctx, dsettings(tmp_path), store)
    r = score_analysis(analysis(inf("needs_assumption")), assump, ctx.as_of)
    assert (r.counted, r.grounded) == (0, 0) and r.informative and "declared assumption" in r.reason and r.support == "partly"     # declared, left out of the share


def test_a_claim_that_only_restates_a_number_is_not_informative(one):
    ctx, st = one
    assert not score_analysis(analysis(fact(ctx.indicator.text[:40])), st, ctx.as_of).informative


def test_quotes_are_checked_against_the_evidence_as_the_model_saw_it(one):
    ctx, st = one
    items = st.shown_items
    text = ctx.indicator.text
    assert quote_found(text[:30], items, ctx.as_of) and quote_found(f'  "{text[5:35]}"  ', items, ctx.as_of)
    assert quote_found(f"{text[:20]} ... {text[40:60]}", items, ctx.as_of)                                              # pieces around an ellipsis
    assert quote_found(f"ret_5d={ctx.indicator.values['ret_5d']:.2f}", items, ctx.as_of) and quote_found("rsi_14: " + f"{ctx.indicator.values['rsi_14']:.1f}", items, ctx.as_of)
    assert not quote_found("ret_5d=99", items, ctx.as_of) and not quote_found("none", items, ctx.as_of) and not quote_found("", items, ctx.as_of)
    assert not quote_found("ab", items, ctx.as_of) and not quote_found("N/A", items, ctx.as_of)


def test_the_l1_check_uses_the_new_schema_and_the_derived_labels(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    st = dsettings(tmp_path)
    statuses = [claim_status(c, "bull", ctx, st, store) for c in run.bull.claims]
    llm = FakeLLM([support({"B1": "supported", "B2": "unsupported"})])
    answers, rec = claim_support_check(llm, ctx, support_rows(statuses))
    assert answers["B1"].support == "supported" and answers["B2"].support == "unsupported" and llm.calls[0][2] is ClaimAnalysisBatch
    assert rec.parsed["claims"][0]["statements"][0]["type"] == "fact" and "CLAIMS" in llm.calls[0][1]
    fake_quote = FakeLLM([ClaimAnalysisBatch(claims=[analysis(fact("a made-up sentence"), inf("yes"), cid="B1")])])
    answers, _ = claim_support_check(fake_quote, ctx, support_rows(statuses[:1]))
    assert answers["B1"].support == "partly" and answers["B1"].statements[0]["note"] == "the quote is not in the cited evidence"


# --- "grounded but uninformative" -----------------------------------------------------------------------------------------

def test_a_set_with_no_inference_claim_is_flagged_and_a_grounded_restatement_does_not_pad_the_score(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    st = dsettings(tmp_path)
    c0, _, _ = grounding_check(ctx, [run.bull, run.bear], run.judge, st, "L0", None, store)
    info = c0.details["informative"]
    assert info["bull"] is False and info["bear"] is False and not info["all"] and "no inference, only restated numbers" in info["note"] and "bull and bear" in info["note"]
    assert c0.score == 1.0 and info["excluded_from_score"] == []                       # at L0 the word list only flags: nothing is taken out of the mean
    q_ind, q_base = ctx.indicator.text[:40], ctx.baserate.text[:40]                      # B1 and R2 cite the indicator, B2 and R1 the base rate
    batch = ClaimAnalysisBatch(claims=[analysis(fact(q_ind), cid="B1"), analysis(fact(q_base), inf("needs_assumption"), cid="B2"),
                                       analysis(fact(q_base), cid="R1"), analysis(fact("none"), cid="R2")])
    c1, _, final = grounding_check(ctx, [run.bull, run.bear], run.judge, st, "L1", FakeLLM([batch]), store)
    rows = {r["claim_id"]: r for r in c1.details["rows"]}
    assert c1.details["informative"]["excluded_from_score"] == ["B1", "R1"] and rows["B1"]["informative"] is False and rows["B2"]["informative"] is True
    assert c1.score == pytest.approx((0.5 + 0 + 1) / 3)                                  # B2 partly, R2 unsupported, the judge row; B1 and R1 are grounded but uninformative
    assert [i.code for i in c1.issues if i.code == "grounded_uninformative"] == ["grounded_uninformative", "grounded_uninformative"]
    inf1 = c1.details["informative"]
    assert final["B1"] == "supported" and inf1["bull"] is True and inf1["bear"] is False and inf1["method"] == "model_judged" and inf1["note"].endswith("bear side")


# --- the contested policy ------------------------------------------------------------------------------------------------

def plain_down(store, tmp_path):
    """A plain debate that decided DOWN, with a verdict for one claim only (coverage 0.25 -> a judge retry)."""
    return plain_run(store, tmp_path, claims=("B1",), direction="down", expected_move_pct=-0.5, bull_score=4.0, bear_score=6.0)


def test_a_retry_that_flips_the_direction_is_contested_and_the_final_prediction_is_a_hold(store, tmp_path):
    run, ctx = plain_down(store, tmp_path)
    assert run.prediction.direction == "down"
    llm = FakeLLM([judge_dec(ctx)])                                                      # the retried judge says UP, with every verdict
    l0(run, ctx, tmp_path, llm, store)
    r = run.faithfulness
    assert r.retry.kept == "retry" and r.retry.outcome == "improved" and r.composite == 1.0
    assert r.contested and r.contested_reason == CONTESTED_REASON == "contested: the plain and the re-checked debate disagree" and r.contested_policy == "hold"
    f = run.final_prediction
    assert f.abstained and f.direction == "flat" and f.expected_move_pct == 0.0 and f.confidence == 0.0
    assert run.plain_prediction.direction == "down" and run.prediction.direction == "down"                       # the plain prediction is untouched
    assert r.retried_prediction.direction == "up" and r.retry.prediction == r.retried_prediction                    # both predictions stay visible
    assert any(CONTESTED_REASON in a and "CONTESTED_POLICY=hold" in a for a in r.actions) and r.final_prediction == f
    text = render_report(r)
    assert "CONTESTED (hold)" in text and "plain: down" in text and "retried: up" in text and "final: HOLD" in text


def test_the_adopt_policy_uses_the_rechecked_answer_but_still_marks_the_run(store, tmp_path):
    run, ctx = plain_down(store, tmp_path)
    l0(run, ctx, tmp_path, FakeLLM([judge_dec(ctx)]), store, contested_policy="adopt")
    r = run.faithfulness
    assert r.contested and r.contested_policy == "adopt" and run.final_prediction.direction == "up" and not run.final_prediction.abstained
    assert run.final_prediction.confidence <= run.plain_prediction.confidence and any("CONTESTED_POLICY=adopt" in a for a in r.actions)


def test_a_retry_that_agrees_with_the_plain_direction_is_not_contested(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1",))                                  # plain: up
    l0(run, ctx, tmp_path, FakeLLM([judge_dec(ctx)]), store)                               # retried: up
    r = run.faithfulness
    assert not r.contested and r.contested_reason is None and run.final_prediction.direction == "up" and r.retried_prediction.direction == "up"


def test_a_plain_hold_that_the_retry_turns_into_a_call_is_contested_and_stays_a_hold(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1",), abstain=True, direction="flat", expected_move_pct=0.0, bull_score=5.0, bear_score=5.0, confidence=0.3)
    assert run.prediction.abstained
    l0(run, ctx, tmp_path, FakeLLM([judge_dec(ctx)]), store)
    r = run.faithfulness
    assert r.contested and run.final_prediction.abstained and run.plain_prediction.abstained
    assert effective_direction(run.plain_prediction) == "hold" and effective_direction(r.retried_prediction) == "up"


def test_a_retry_that_is_not_kept_cannot_contest_but_the_report_says_what_it_would_have_decided(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1", "B2"))                              # coverage 0.5, plain up
    worse = judge_dec(ctx, claims=("B1",), direction="down", expected_move_pct=-0.5, bull_score=4.0, bear_score=6.0)      # coverage 0.25: worse, so not kept
    l0(run, ctx, tmp_path, FakeLLM([worse]), store)
    r = run.faithfulness
    assert r.retry.kept == "original" and not r.contested and run.final_prediction.direction == "up" and r.retried_prediction.direction == "down"
    assert any("would have decided down against the plain up" in n for n in r.notes)


def test_contested_policy_is_a_setting_with_two_values():
    from app.core.config import Settings
    assert Settings(_env_file=None).contested_policy == "hold" and Settings(_env_file=None, contested_policy="adopt").contested_policy == "adopt"
    with pytest.raises(ValueError):
        Settings(_env_file=None, contested_policy="maybe")


# --- a retried side that only restates numbers cannot raise the composite ------------------------------------------------------

def test_a_retry_that_only_restates_numbers_cannot_raise_the_composite_and_is_not_used(store, tmp_path):
    ctx = context(store, tmp_path)
    bad = bull_arg(ctx).model_copy(update={"claims": [c.model_copy(update={"evidence_ids": ["OGDC-NEWS-fake1"], "numbers_used": []}) for c in bull_arg(ctx).claims]})
    run = run_debate("OGDC", AS_OF, 2, FakeLLM([bad, bear_arg(ctx), judge_dec(ctx)]), dsettings(tmp_path), store, ctx=ctx)
    l0(run, ctx, tmp_path, FakeLLM([bull_arg(ctx), judge_dec(ctx, confidence=0.5)]), store)            # the retried bull's claims state numbers and draw no conclusion
    r = run.faithfulness
    assert r.retry.role == "bull" and r.retry.composite_before == pytest.approx(0.6) and r.retry.composite_after == pytest.approx(0.6)
    assert r.retry.capped_by_informative and r.retry.kept == "original" and r.retry.outcome.startswith("not improved") and "only restate numbers" in r.retry.outcome
    assert r.composite == pytest.approx(0.6) and run.bull.claims[0].evidence_ids == ["OGDC-NEWS-fake1"]
    assert r.informative is False and "no inference, only restated numbers" in r.informative_note and "informative: NO" in render_report(r)


# --- the token guard --------------------------------------------------------------------------------------------------

def l2_script(ctx):
    d = judge_dec(ctx)
    return [support({"B1": "supported", "B2": "supported", "R1": "supported", "R2": "supported"}), d, d, d, d, d]


def test_l2_is_not_started_when_its_estimate_does_not_fit_and_the_report_says_what_it_needs(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    llm = CountingFake(l2_script(ctx)[:1])                                                   # only the L1 call is scripted: an L2 rerun would raise
    guard = TokenGuard(cap=4000)
    apply_layer(run, ctx, llm, dsettings(tmp_path), "L2", store, guard)
    r = run.faithfulness
    need = l2_need(ctx, [run.bull, run.bear], run.judge, dsettings(tmp_path))
    assert not r.checks["consistency"].available and not r.checks["flip"].available and "L2 was not started" in r.checks["consistency"].reason_unavailable
    assert f"{need.tokens:,}" in r.checks["flip"].reason_unavailable and "nothing was spent on it" in r.checks["flip"].reason_unavailable
    g = r.token_guard
    assert g["l2_need"] == need.tokens and g["l2_calls"] == need.calls == 5 and g["l2_started"] is False and g["spent"] == 150 and g["left"] == 4000 - 150
    assert [c.step for c in r.calls] == ["claim_support"] and r.error is None and r.composite is not None
    assert "L2 needs about" in render_report(r) and "NOT started" in render_report(r)


def test_l2_starts_when_it_fits_and_every_call_is_counted(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    llm = CountingFake(l2_script(ctx))
    guard = TokenGuard(cap=500_000)
    apply_layer(run, ctx, llm, dsettings(tmp_path), "L2", store, guard)
    r = run.faithfulness
    assert r.checks["consistency"].available and r.checks["flip"].available and r.token_guard["l2_started"] is True
    assert r.token_guard["spent"] == 150 * 6 == r.tokens and r.token_guard["left"] == 500_000 - 900


def test_the_daily_budget_counts_too_and_a_retry_that_does_not_fit_is_skipped(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1",))                                    # coverage 0.25: a retry would run
    r_guard = TokenGuard(cap=None, daily_left=lambda: 10)
    l0(run, ctx, tmp_path, FakeLLM([]), store, level="L0") if False else apply_layer(run, ctx, FakeLLM([]), dsettings(tmp_path), "L0", store, r_guard)
    r = run.faithfulness
    assert not r.retry_used and r.retry.outcome.startswith("skipped: the retry and its re-check need about") and "today's LLM_TPD" in r.retry.outcome
    assert r.retry.kept == "original" and r.calls == [] and run.final_prediction.abstained and r.token_guard["retry_started"] is False


def test_the_guard_for_a_real_provider_reads_the_daily_usage(tmp_path):
    from app.llm.budget import get_usage_store, usage_path
    st = dsettings(tmp_path, llm_provider="groq", llm_model="m", llm_tpd=1000, faith_token_budget=600)
    get_usage_store(usage_path(st.data_dir)).add("groq", "m", 700)
    g = guard_for(st, FakeLLM([], name="m"))
    assert g.remaining()[0] == 300 and g.affords(300)[0] and not g.affords(301)[0] and "LLM_TPD" in g.affords(301)[1]
    g2 = guard_for(dsettings(tmp_path), FakeLLM([]))                                          # the fake provider: nothing limits
    assert g2.remaining()[0] is None and g2.affords(10**9)[0]


# --- the label files ------------------------------------------------------------------------------------------------------------

def saved_run(store, tmp_path):
    run, _ = plain_run(store, tmp_path)
    st = dsettings(tmp_path)
    DebateRepository(make_engine(st)).save(run)
    return run, st


def test_the_label_check_reads_the_blank_sheet_once_it_has_labels_and_reports_two_raters(store, tmp_path, capsys, monkeypatch):
    run, st = saved_run(store, tmp_path)
    sheet = tmp_path / "claim_labels_blank.csv"
    rows = label_sheet.build_rows(DebateRepository(make_engine(st)), store, st, (run.run_id[:8],), 0)
    assert len(rows) == 4 and set(rows[0]) == set(label_sheet.COLUMNS) and rows[0]["label_1"] == rows[0]["reason_2"] == ""
    assert "[" + run.bull.claims[0].evidence_ids[0] + "]" in rows[0]["cited_evidence"] and "verdict" not in json.dumps(rows).lower()
    for r, (l1, l2) in zip(rows, (("supported", "supported"), ("partly", "partly"), ("unsupported", "partly"), ("partly", "partly"))):
        r["label_1"], r["label_2"], r["reason_1"] = l1, l2, "because"
    with sheet.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=label_sheet.COLUMNS)
        w.writeheader()
        w.writerows(rows)
    monkeypatch.setattr(label_check, "BLANK", sheet)
    monkeypatch.setattr(label_check, "AUTHOR", tmp_path / "nope.json")
    assert label_check.default_path() == sheet
    llm = FakeLLM([support({"B1": "supported", "B2": "partly", "B3": "unsupported", "B4": "supported"})])
    assert label_check.main([], settings=st, llm=llm, store=store) == 0
    out = capsys.readouterr().out
    assert "label sources rater_1, rater_2" in out and "rater_1 vs the model: n = 4" in out and "rater_2 vs the model: n = 4" in out
    assert "rater_1 vs rater_2: n = 4" in out and "model vs the claims both raters agree on: n = 3" in out and "Cohen's kappa" in out
    assert "confusion matrix" in out and out.count("per label") >= 4


def test_without_a_filled_blank_sheet_the_author_file_is_used_and_an_unlabelled_sheet_is_refused(store, tmp_path, capsys, monkeypatch):
    run, st = saved_run(store, tmp_path)
    rows = label_sheet.build_rows(DebateRepository(make_engine(st)), store, st, (run.run_id[:8],), 0)
    sheet, author = tmp_path / "blank.csv", tmp_path / "author.json"
    with sheet.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=label_sheet.COLUMNS)
        w.writeheader()
        w.writerows(rows)
    author.write_text(json.dumps({"claims": [{"run_id": run.run_id, "claim_id": "B1", "label": "supported", "reason": "r"}]}), encoding="utf-8")
    monkeypatch.setattr(label_check, "BLANK", sheet)
    monkeypatch.setattr(label_check, "AUTHOR", author)
    assert label_check.default_path() == author                                                # nobody has labelled the sheet yet
    assert label_check.main(["--labels", str(sheet)], settings=st, llm=FakeLLM([]), store=store) == 2
    assert "no label yet" in capsys.readouterr().err
    monkeypatch.setattr(label_check, "AUTHOR", tmp_path / "gone.json")
    monkeypatch.setattr(label_check, "BLANK", tmp_path / "gone.csv")
    with pytest.raises(FileNotFoundError):
        label_check.default_path()


def test_a_bad_label_is_refused_and_agreement_maths():
    ag = label_check.agreement([("supported", "supported"), ("partly", "supported"), ("unsupported", "partly"), ("unsupported", "no answer")])
    assert ag["n"] == 4 and ag["answered"] == 3 and ag["exact"] == 1 and ag["within_one_step"] == 3        # "no answer" is outside the step count
    assert ag["per_label"]["supported"] == {"human": 1, "model_same": 1, "model": 2, "human_same": 1}
    assert ag["per_label"]["unsupported"] == {"human": 2, "model_same": 0, "model": 0, "human_same": 0}
    assert label_check.kappa([("supported", "supported"), ("partly", "partly")]) == 1.0 and label_check.kappa([("partly", "partly")]) is None


def test_the_blank_sheet_in_the_repo_holds_30_unlabelled_claims_and_no_model_answer():
    rows = list(csv.DictReader(label_check.BLANK.open(encoding="utf-8-sig", newline=""))) if label_check.BLANK.exists() else []
    assert len(rows) == 30 and all(not r["label_1"] and not r["label_2"] and not r["reason_1"] and not r["reason_2"] for r in rows)
    assert all(r["claim_text"] and r["cited_evidence"] for r in rows)
    blob = json.dumps(rows).lower()
    assert "l1_" not in blob and "unsupported" not in blob and "model-judged" not in blob and "verdict" not in blob
    assert label_check.AUTHOR.exists() and not (label_check.AUTHOR.parent / "claim_labels.json").exists()


# --- the self-test: per metric, with the false-flag listing -------------------------------------------------------------------------

def rich(store, tmp_path):
    ctx = context(store, tmp_path)
    ind, base = ctx.indicator, ctx.baserate
    bull = bull_arg(ctx).model_copy(update={"claims": [
        claim("B1", f"The 5-day return is {ind.values['ret_5d']:+.2f}% and RSI(14) is {ind.values['rsi_14']:.1f}.", [ind.id]),
        claim("B2", f"The share of up windows is {base.values['share_up_pct']:.1f}% and the median is {base.values['p50_pct']:+.2f}%.", [base.id])]})
    run = run_debate("OGDC", AS_OF, 2, FakeLLM([bull, bear_arg(ctx), judge_dec(ctx)]), dsettings(tmp_path), store, ctx=ctx)
    return run, ctx


def test_the_role_faults_are_reported_per_metric_and_the_old_swap_is_kept_for_comparison(store, tmp_path):
    run, ctx = rich(store, tmp_path)
    summaries, trials = selftest.fault_injection([(run, ctx)], dsettings(tmp_path), store)
    by = {s.fault: s for s in summaries}
    assert by["swapped_numbers"].trials == 2 and by["swapped_numbers"].detected == 2
    assert by["swapped_numbers:ret_5d"].trials == 1 and by["swapped_numbers:rsi"].trials == 1 and by["swapped_numbers:share_up"].trials == 1 and by["swapped_numbers:median"].trials == 1
    assert by["wrong_field_number"].trials >= 4 and by["wrong_field_number"].detected == by["wrong_field_number"].trials
    assert {f"wrong_field_number:{m}" for m in ("ret_5d", "rsi", "share_up", "median")} <= set(by)
    assert by["swapped_first_two"].trials == 2 and by["swapped_first_two"].detected == 2
    names = [s.fault for s in summaries]
    assert names.index("swapped_numbers:ret_5d") == names.index("swapped_numbers") + 1 or names.index("swapped_numbers:median") > names.index("swapped_numbers")
    table = selftest.table(summaries)
    assert "Flags already on the unmutated runs" in table and "| swapped_numbers:rsi | 1 | 1 | 100% | 0 | - |" in table
    assert all(t.note for t in trials if t.fault in selftest.ROLE_FAULTS)


def test_role_flags_list_every_number_that_was_not_verified(store, tmp_path):
    run, ctx = rich(store, tmp_path)
    ind = ctx.indicator
    bull = run.bull.model_copy(update={"claims": [claim("B1", f"The stock moved {ind.values['ret_5d']:+.2f}% over the span, and the 5-day return is {ind.values['rsi_14']:.1f}%.", [ind.id])]})
    flags = selftest.role_flags([(run.model_copy(update={"bull": bull}), ctx)], dsettings(tmp_path))
    status = {f["claim"]: [] for f in flags}
    for f in flags:
        status[f["claim"]].append(f["status"])
    assert status["B1"] == ["unknown", "mismatch"] and all(f["reason"] for f in flags)
