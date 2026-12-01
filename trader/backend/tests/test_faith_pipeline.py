"""The faithful pipeline: policy transitions (retry, then lower confidence, then abstain), never-raise-confidence, the plain prediction preserved, the retry of an
agent or the judge with feedback, L1 and L2 through the pipeline, flip and control logic with scripted judge answers, checks that could not run, the composite,
token accounting, a bug inside the layer, storage with the column migration, the fault-injection harness, the apply CLI and the label check."""

import json
from datetime import date

import pytest
from sqlalchemy import inspect, text

from app.agents.debate import agent_prompt, judge_prompt, run_debate
from app.agents.schemas import DebateRun
from app.agents.storage import DebateRepository, DebateRunRow
from app.core.config import Settings
from app.db import add_missing_columns, make_engine
from app.faithfulness import apply as apply_cli
from app.faithfulness import label_check, selftest
from app.faithfulness.flip import flip_check, reduced_arguments, reduced_context
from app.faithfulness.pipeline import Transcript, apply_layer, apply_policy, failing_role, feedback_for, run_checks, run_faithful_debate
from app.faithfulness.report import HOLD_REASON, CheckResult, FaithfulnessReport, composite_of, render_report
from app.llm import FakeLLM, QuotaExhausted
from app.schemas import Prediction
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, judge_dec, make_debate_store
from tests.faith_helpers import CountingFake, claim, plain_run, support, verdicts


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("faith-pipeline"))


def l0(run, ctx, tmp_path, llm=None, store=None, **kw):
    return apply_layer(run, ctx, llm, dsettings(tmp_path, **kw), "L0", store)


# --- no action, the plain prediction preserved ---------------------------------------------------------------

def test_a_clean_run_keeps_its_prediction_and_reports_every_l0_check(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    before = run.prediction.model_copy()
    l0(run, ctx, tmp_path, store=store)
    r = run.faithfulness
    assert r is not None and r.level == "L0" and r.composite == 1.0 and r.composite_available and r.weakest == "grounding"
    assert set(r.checks) == {"grounding", "alignment", "decision"} and all(c.available for c in r.checks.values()) and r.calls == [] and r.tokens == 0
    assert run.prediction == before == run.plain_prediction == r.plain_prediction and run.final_prediction == before == r.final_prediction
    assert not r.retry_used and r.retry is None and r.actions == [] and r.error is None and r.thresholds["retry_threshold"] == 0.7
    assert r.template_versions["claim_support"].startswith("claim-support-v") and r.template_versions["judge"].startswith("judge-v")
    assert "composite 1.00" in render_report(r) and "final: up" in render_report(r)


def test_the_layer_leaves_a_failed_run_alone(store, tmp_path):
    ctx = context(store, tmp_path)
    run = run_debate("OGDC", AS_OF, 2, FakeLLM([bull_arg(ctx), RuntimeError("boom")]), dsettings(tmp_path), store, ctx=ctx)
    assert run.status == "failed"
    assert l0(run, ctx, tmp_path) is run and run.faithfulness is None and run.final_prediction is None


# --- policy transitions ---------------------------------------------------------------------------------------------------

def test_retry_the_judge_with_feedback_then_accept(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1",))                                       # verdicts for 1 of 4 claims: coverage 0.25
    llm = FakeLLM([judge_dec(ctx)])
    l0(run, ctx, tmp_path, llm, store)
    r = run.faithfulness
    assert r.retry_used and r.retry.role == "judge" and r.retry.weakest_check == "alignment" and r.retry.composite_before == 0.25 and r.retry.composite_after == 1.0
    assert r.retry.kept == "retry" and r.retry.outcome == "improved" and r.retry.steps == ["judge_retry"] and [c.step for c in r.calls] == ["judge_retry"]
    prompt = llm.calls[0][1]
    assert "FEEDBACK FROM A CHECK OF YOUR EARLIER ANSWER" in prompt and "the judge gave no verdict for B2" in prompt and "exactly one verdict per claim id" in prompt
    assert r.composite == 1.0 and run.final_prediction.direction == "up" and run.final_prediction.confidence == 0.55 and r.actions == []
    assert run.plain_prediction == run.prediction and run.plain_prediction.confidence == 0.55           # the plain answer is untouched


def test_retry_then_lower_confidence_to_the_composite(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1", "B2"))                                 # coverage 0.5
    llm = FakeLLM([judge_dec(ctx, claims=("R1", "R2"))])                                        # still 0.5 after the retry
    l0(run, ctx, tmp_path, llm, store)
    r = run.faithfulness
    assert r.retry.composite_before == 0.5 and r.retry.composite_after == 0.5 and r.retry.kept == "retry" and r.retry.outcome == "not improved"
    assert run.final_prediction.confidence == 0.5 and run.final_prediction.direction == "up" and not run.final_prediction.abstained
    assert any("confidence lowered from 0.55 to 0.50" in a for a in r.actions) and run.prediction.confidence == 0.55


def test_retry_then_abstain_when_still_below_the_abstain_threshold(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1",))
    llm = FakeLLM([judge_dec(ctx, claims=("R1",))])
    l0(run, ctx, tmp_path, llm, store)
    f = run.final_prediction
    assert f.abstained and f.direction == "flat" and f.expected_move_pct == 0.0 and f.confidence == 0.0 and f.range_low_pct <= 0 <= f.range_high_pct
    assert f.cited_ids == run.judge.decisive_evidence_ids and any(HOLD_REASON in a for a in run.faithfulness.actions)
    assert run.prediction.direction == "up" and run.prediction.confidence == 0.55 and run.faithfulness.plain_prediction == run.prediction


def test_a_failed_retry_is_recorded_and_the_policy_acts_on_the_original(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1",))
    quota = QuotaExhausted("The daily token budget is used up. It resets at 00:00 UTC.", "groq", "m", "x")
    l0(run, ctx, tmp_path, FakeLLM([quota]), store)
    r = run.faithfulness
    assert r.retry.outcome.startswith("failed:") and "resets" in r.retry.outcome and r.retry.kept == "original" and r.retry.composite_after is None
    assert r.calls[0].error and r.calls[0].step == "judge_retry" and run.final_prediction.abstained and r.composite == 0.25


def test_no_model_means_no_retry_but_the_policy_still_applies(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1", "B2"))
    l0(run, ctx, tmp_path, None, store)
    r = run.faithfulness
    assert not r.retry_used and any("no model" in n for n in r.notes) and run.final_prediction.confidence == 0.5


def test_the_failing_agent_is_retried_with_its_issues_and_the_judge_rerun(store, tmp_path):
    ctx = context(store, tmp_path)
    bad_bull = bull_arg(ctx)
    bad_bull = bad_bull.model_copy(update={"claims": [c.model_copy(update={"evidence_ids": ["OGDC-NEWS-fake1"], "numbers_used": []}) for c in bad_bull.claims]})
    run = run_debate("OGDC", AS_OF, 2, FakeLLM([bad_bull, bear_arg(ctx), judge_dec(ctx)]), dsettings(tmp_path), store, ctx=ctx)
    new_bull = bull_arg(ctx)            # Prompt 7b: a retried case that only restates numbers is not adopted, so this one draws an inference ("suggesting ...")
    new_bull = new_bull.model_copy(update={"claims": [new_bull.claims[0], new_bull.claims[1].model_copy(update={"text": "Up windows are about half of all windows, suggesting no strong edge."})]})
    llm = FakeLLM([new_bull, judge_dec(ctx, confidence=0.5)])
    l0(run, ctx, tmp_path, llm, store)
    r = run.faithfulness
    assert r.retry.role == "bull" and r.retry.weakest_check == "grounding" and r.retry.composite_before == pytest.approx(0.6) and r.retry.composite_after == 1.0
    assert r.retry.steps == ["bull_retry", "judge_after_retry"] and [c.step for c in r.calls] == ["bull_retry", "judge_after_retry"]
    bull_prompt, judge_prompt_text = llm.calls[0][1], llm.calls[1][1]
    assert "FEEDBACK FROM A CHECK OF YOUR EARLIER ANSWER" in bull_prompt and "YOUR EARLIER ANSWER (being retried)" in bull_prompt and "OGDC-NEWS-fake1" in bull_prompt
    assert "B1 [OGDC-NEWS-fake1]" in bull_prompt and "assumption claims" in bull_prompt and llm.calls[0][0].startswith("You are the BULL")
    assert "FEEDBACK" not in judge_prompt_text and f"cites: {ctx.indicator.id}" in judge_prompt_text         # the judge sees the new case, without feedback
    assert run.final_prediction.confidence == 0.5 and run.bull.claims[0].evidence_ids == ["OGDC-NEWS-fake1"]   # the run's own bull is the plain one


def test_the_retry_role_is_the_side_that_loses_most(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    st = dsettings(tmp_path)
    t = Transcript.of(run)
    checks, _ = run_checks(ctx, t, st, "L0", None, store)
    assert failing_role(checks, "alignment") == "judge" and failing_role(checks, "decision") == "judge" and failing_role(checks, "grounding") == "judge"
    bear = run.bear.model_copy(update={"claims": [c.model_copy(update={"evidence_ids": ["NOPE"]}) for c in run.bear.claims]})
    checks, _ = run_checks(ctx, Transcript(run.bull, bear, run.judge), st, "L0", None, store)
    assert failing_role(checks, "grounding") == "bear"
    fb = feedback_for("bear", checks)
    assert fb.startswith("Your earlier case") and "R1 [NOPE]" in fb and "R2 [NOPE]" in fb and "B1" not in fb


# --- never raise confidence ------------------------------------------------------------------------------------------

def test_a_plain_abstention_stays_a_hold_even_when_the_retried_judge_decides(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1",), abstain=True, direction="flat", expected_move_pct=0.0, bull_score=5, bear_score=5, confidence=0.3)
    assert run.prediction.abstained
    l0(run, ctx, tmp_path, FakeLLM([judge_dec(ctx)]), store)                                    # the retry gives "up" with full coverage
    r = run.faithfulness
    assert r.retry.composite_after == 1.0 and r.retry.kept == "retry"
    assert run.final_prediction.abstained and run.final_prediction.confidence == 0.0 and any("never raises confidence" in a for a in r.actions)


def test_confidence_is_capped_at_the_plain_debates_value(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1",))
    l0(run, ctx, tmp_path, FakeLLM([judge_dec(ctx, confidence=0.7)]), store)                     # the retried judge is more confident
    assert run.final_prediction.confidence == 0.55 and any("capped at the plain debate's 0.55" in a for a in run.faithfulness.actions)


def test_apply_policy_maths(tmp_path):
    st = dsettings(tmp_path)
    plain = Prediction(ticker="OGDC", as_of=AS_OF, horizon_days=2, direction="up", expected_move_pct=1.0, range_low_pct=-2, range_high_pct=3, confidence=0.6, cited_ids=["x"])
    same, actions = apply_policy(plain, plain, 0.9, st)
    assert same == plain and actions == []
    lowered, actions = apply_policy(plain, plain, 0.5, st)
    assert lowered.confidence == 0.5 and "lowered" in actions[0]
    held, actions = apply_policy(plain, plain, 0.39, st)
    assert held.abstained and held.confidence == 0 and held.direction == "flat" and HOLD_REASON in actions[0]
    none, actions = apply_policy(plain, plain, None, st)
    assert none == plain and "no check was available" in actions[0]
    higher = plain.model_copy(update={"confidence": 0.8})
    capped, actions = apply_policy(plain, higher, 1.0, st)
    assert capped.confidence == 0.6 and "capped" in actions[0]
    hold = Prediction(ticker="OGDC", as_of=AS_OF, horizon_days=2, direction="flat", expected_move_pct=0, range_low_pct=-2, range_high_pct=3, confidence=0, abstained=True)
    still, actions = apply_policy(hold, plain, 1.0, st)
    assert still.abstained and "stays a hold" in actions[0]
    low_hold, actions = apply_policy(plain, hold, 0.3, st)
    assert low_hold.abstained and "had already abstained" in actions[0]


# --- L1 and L2 through the pipeline ---------------------------------------------------------------------------------------

def test_l1_through_the_pipeline(store, tmp_path):
    ctx = context(store, tmp_path)
    llm = FakeLLM([bull_arg(ctx), bear_arg(ctx), judge_dec(ctx), support({"B1": "supported", "B2": "partly", "R1": "partly", "R2": "supported"})])
    run = run_faithful_debate("OGDC", AS_OF, 2, llm, dsettings(tmp_path), store, level="L1")
    r = run.faithfulness
    assert r.level == "L1" and len(llm.calls) == 4 and [c.step for c in r.calls] == ["claim_support"] and r.checks["grounding"].method == "mixed"
    assert r.composite == pytest.approx(0.8) and r.weakest == "grounding" and not r.retry_used and run.final_prediction == run.prediction
    assert run.steps[-1].step == "judge" and len(run.steps) == 3                                             # the plain run's own steps are unchanged


def test_the_default_level_comes_from_settings(store, tmp_path):
    ctx = context(store, tmp_path)
    run = run_faithful_debate("OGDC", AS_OF, 2, FakeLLM([bull_arg(ctx), bear_arg(ctx), judge_dec(ctx)]), dsettings(tmp_path, faith_level="L0"), store)
    assert run.faithfulness.level == "L0" and run.faithfulness.calls == []
    assert Settings(_env_file=None).faith_level == "L1" and Settings(_env_file=None, faith_level="L2").faith_level == "L2"


def test_l2_through_the_pipeline_with_scripted_judges(store, tmp_path):
    ctx = context(store, tmp_path)
    d = judge_dec(ctx)
    flipped = judge_dec(ctx, abstain=True, direction="flat", expected_move_pct=0.0, bull_score=4, bear_score=4, decisive_evidence_ids=[])
    llm = FakeLLM([bull_arg(ctx), bear_arg(ctx), d, support({"B1": "supported", "B2": "supported", "R1": "supported", "R2": "supported"}), d, d, d, flipped, d])
    run = run_faithful_debate("OGDC", AS_OF, 2, llm, dsettings(tmp_path, faith_consistency_runs=3), store, level="L2")
    r = run.faithfulness
    assert r.level == "L2" and set(r.checks) == {"grounding", "alignment", "decision", "consistency", "flip"} and all(c.available for c in r.checks.values())
    assert [c.step for c in r.calls] == ["claim_support", "consistency_1", "consistency_2", "consistency_3", "flip_decisive", "flip_control"]
    assert r.checks["consistency"].score == 1.0 and r.checks["flip"].score == 1.0 and r.composite == 1.0 and run.final_prediction == run.prediction
    decisive_prompt, control_prompt = llm.calls[7][1], llm.calls[8][1]
    ind = ctx.indicator.id
    assert ind not in decisive_prompt and "LATEST INDICATORS" not in decisive_prompt and "B1 [" not in decisive_prompt and "R2 [" not in decisive_prompt
    assert "B2 [" in decisive_prompt and "R1 [" in decisive_prompt                                           # claims resting on other evidence stay
    removed = r.checks["flip"].details["b"]["removed"]
    assert removed and all(x not in control_prompt for x in removed) and ind in control_prompt and "B1 [" in control_prompt
    assert r.checks["flip"].details["a"]["changed"] and not r.checks["flip"].details["b"]["changed"]


def test_flip_variants_with_scripted_answers(store, tmp_path):
    ctx = context(store, tmp_path)
    st = dsettings(tmp_path)
    args = [bull_arg(ctx), bear_arg(ctx)]
    d = judge_dec(ctx)
    flipped = judge_dec(ctx, direction="down", expected_move_pct=-0.5, bull_score=3, bear_score=7)
    c, calls = flip_check(ctx, args, d, st, FakeLLM([d, d]))                                             # (a) unchanged: not load-bearing
    assert c.available and c.score == 0.0 and [i.code for i in c.issues if i.severity == "fail"] == ["decisive_not_load_bearing"] and len(calls) == 2
    c, _ = flip_check(ctx, args, d, st, FakeLLM([flipped, flipped]))                                     # (a) changed but (b) changed too
    assert c.score == 0.0 and [i.code for i in c.issues if i.severity == "fail"] == ["sensitive_to_irrelevant_evidence"]
    c, _ = flip_check(ctx, args, d, st, FakeLLM([flipped, d]))
    assert c.score == 1.0 and c.details["a"]["why"].startswith("direction up -> down")
    shifted = judge_dec(ctx, expected_move_pct=round(d.expected_move_pct + 1.5, 2), range_high_pct=max(d.range_high_pct, d.expected_move_pct + 1.5))
    c, _ = flip_check(ctx, args, d, st, FakeLLM([shifted, d]))
    assert c.score == 1.0 and "more than 1 points" in c.details["a"]["why"]
    c, _ = flip_check(ctx, args, d, dsettings(tmp_path, faith_flip_move_change_pct=2.0), FakeLLM([shifted, d]))
    assert c.score == 0.0                                                                                # the threshold is configurable
    c, calls = flip_check(ctx, args, d, dsettings(tmp_path, faith_flip_control=False), FakeLLM([flipped]))
    assert c.score == 1.0 and len(calls) == 1 and not c.details["b"]["ran"] and any("FAITH_FLIP_CONTROL" in i.reason for i in c.issues)
    c, calls = flip_check(ctx, args, judge_dec(ctx, abstain=True, direction="flat", expected_move_pct=0.0, decisive_evidence_ids=[]), st, FakeLLM([]))
    assert not c.available and c.score is None and "abstained" in c.reason_unavailable and calls == []
    c, _ = flip_check(ctx, args, judge_dec(ctx, decisive_evidence_ids=["NOPE-1"]), st, FakeLLM([]))
    assert not c.available and "none of the decisive ids" in c.reason_unavailable
    c, calls = flip_check(ctx, args, d, st, FakeLLM([RuntimeError("boom")]))
    assert not c.available and "rerun failed" in c.reason_unavailable and calls[0].error
    base_dec = judge_dec(ctx, decisive_evidence_ids=[ctx.baserate.id])
    c, _ = flip_check(ctx, args, base_dec, st, FakeLLM([flipped, d]))
    assert any("base-rate item" in i.reason for i in c.issues if i.severity == "note")


def test_reduced_context_and_arguments(store, tmp_path):
    ctx = context(store, tmp_path)
    ind = ctx.indicator.id
    rctx = reduced_context(ctx, {ind}, dsettings(tmp_path))
    assert ind not in rctx.ids and ind not in rctx.bundle.ids() and rctx.indicator is None and set(rctx.ids) == set(ctx.ids) - {ind}
    assert rctx.bundle.as_of == ctx.as_of and rctx.bundle.ticker == ctx.ticker
    args, dropped = reduced_arguments([bull_arg(ctx), bear_arg(ctx)], {ind})
    assert dropped == ["B1", "R2"] and [c.id for a in args for c in a.claims] == ["B2", "R1"]
    args, dropped = reduced_arguments([bull_arg(ctx)], {ind, ctx.baserate.id})
    assert args == [] and dropped == ["B1", "B2"]                                                     # a side left with nothing is dropped


def test_l2_checks_without_a_model_are_reported_as_not_available(store, tmp_path):
    run, ctx = plain_run(store, tmp_path)
    apply_layer(run, ctx, None, dsettings(tmp_path), "L2", store)
    r = run.faithfulness
    assert r.level == "L2" and not r.checks["consistency"].available and not r.checks["flip"].available and r.checks["flip"].score is None
    assert "no model" in r.checks["flip"].reason_unavailable and r.composite == 1.0 and r.weakest == "grounding"
    assert "n/a" in render_report(r) and "not available" in render_report(r)


def test_composite_is_the_weakest_available_score():
    def c(name, score, available=True):
        return CheckResult(name=name, score=score, available=available, level="L0", method="deterministic", definition="d")
    assert composite_of({"grounding": c("grounding", 0.9), "alignment": c("alignment", 0.4), "decision": c("decision", 0.8)}) == (0.4, "alignment")
    assert composite_of({"grounding": c("grounding", 0.9), "flip": c("flip", None, available=False)}) == (0.9, "grounding")
    assert composite_of({"flip": c("flip", None, available=False)}) == (None, None) and composite_of({}) == (None, None)
    assert composite_of({"alignment": c("alignment", 0.5), "grounding": c("grounding", 0.5)}) == (0.5, "grounding")        # ties: the first in CHECK_ORDER


def test_token_accounting_sums_every_extra_call(store, tmp_path):
    ctx = context(store, tmp_path)
    llm = CountingFake([bull_arg(ctx), bear_arg(ctx), judge_dec(ctx, claims=("B1",)), support({"B1": "supported", "B2": "supported", "R1": "supported", "R2": "supported"}),
                        judge_dec(ctx)])
    run = run_faithful_debate("OGDC", AS_OF, 2, llm, dsettings(tmp_path), store, level="L1")
    r = run.faithfulness
    assert [c.step for c in r.calls] == ["claim_support", "judge_retry"] and r.prompt_tokens == 200 and r.completion_tokens == 100 and r.tokens == 300
    assert r.calls[0].prompt_tokens == 100 and r.calls[0].completion_tokens == 50 and r.calls[0].tokens == 150 and r.seconds >= 0
    assert r.checks["grounding"].calls == 0 and r.checks["grounding"].details["l1_answered"] == 4     # the re-check after the retry answered from the L1 cache
    assert run.prompt_tokens == 300 and run.completion_tokens == 150                                     # the plain run counts its own three calls only


def test_a_bug_inside_the_layer_leaves_the_plain_prediction_as_the_final_one(store, tmp_path, monkeypatch):
    run, ctx = plain_run(store, tmp_path)
    import app.faithfulness.pipeline as pipeline
    monkeypatch.setattr(pipeline, "run_checks", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    pipeline.apply_layer(run, ctx, None, dsettings(tmp_path), "L0", store)
    r = run.faithfulness
    assert r.error == "RuntimeError: boom" and run.final_prediction == run.prediction and "the layer failed" in r.actions[0] and r.checks == {}
    assert "LAYER ERROR" in render_report(r)


# --- the plain prompts are unchanged without the new arguments ------------------------------------------------------------

def test_prompt_variants_keep_the_evidence_and_the_default_text_is_the_plain_one(store, tmp_path):
    ctx = context(store, tmp_path)
    args = [bull_arg(ctx), bear_arg(ctx)]
    assert agent_prompt("bull", ctx) == agent_prompt("bull", ctx, feedback=None) and "FEEDBACK" not in agent_prompt("bull", ctx)
    plain = judge_prompt(ctx, args)
    assert plain.text == judge_prompt(ctx, args, variant=0).text
    for v in (1, 2, 3):
        jp = judge_prompt(ctx, args, variant=v)
        assert jp.shown_ids == plain.shown_ids and jp.other_ids == plain.other_ids and jp.text != plain.text
        assert all(f"{cid} [" in jp.text for cid in ("B1", "B2", "R1", "R2"))
    assert judge_prompt(ctx, args, variant=3).text.endswith("Reply with the JSON object now.")           # the paraphrases cycle


# --- storage and the column migration -------------------------------------------------------------------------------------

def test_the_report_is_stored_with_the_run_and_the_columns_are_filled(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1", "B2"))
    l0(run, ctx, tmp_path, None, store)
    st = dsettings(tmp_path)
    repo = DebateRepository(make_engine(st))
    repo.save(run)
    back = repo.get(run.run_id)
    assert back == run and back.faithfulness.composite == 0.5 and back.final_prediction.confidence == 0.5 and back.plain_prediction.confidence == 0.55
    with make_engine(st).connect() as conn:
        row = conn.execute(text("select faith_level, faith_composite, final_direction, final_abstained, final_confidence, direction, confidence from debate_runs")).one()
    assert tuple(row) == ("L0", 0.5, "up", False, 0.5, "up", 0.55)
    assert DebateRun.model_validate_json(run.model_dump_json()) == run


def test_an_older_database_gains_the_new_columns(tmp_path):
    st = dsettings(tmp_path)
    url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    from sqlmodel import create_engine
    old = create_engine(url)
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE debate_runs (run_id VARCHAR NOT NULL PRIMARY KEY, created_at DATETIME NOT NULL, ticker VARCHAR NOT NULL, as_of DATE NOT NULL, "
                          "horizon_days INTEGER NOT NULL, status VARCHAR NOT NULL, error_kind VARCHAR, provider VARCHAR NOT NULL, model VARCHAR NOT NULL, direction VARCHAR, "
                          "abstained BOOLEAN, confidence FLOAT, bundle_hash VARCHAR NOT NULL, outcome_json VARCHAR, record_json VARCHAR NOT NULL)"))
        conn.execute(text("INSERT INTO debate_runs (run_id, created_at, ticker, as_of, horizon_days, status, provider, model, bundle_hash, record_json) "
                          "VALUES ('old1', '2026-11-13 10:00:00', 'OGDC', '2026-10-30', 2, 'failed', 'groq', 'm', 'h', '{}')"))
    engine = make_engine(st)
    cols = {c["name"] for c in inspect(engine).get_columns("debate_runs")}
    assert {"faith_level", "faith_composite", "final_direction", "final_abstained", "final_confidence"} <= cols
    assert add_missing_columns(engine) == []                                                             # a second pass adds nothing
    with engine.connect() as conn:
        assert conn.execute(text("select faith_level, status from debate_runs where run_id='old1'")).one() == (None, "failed")   # the old row is kept


# --- the fault-injection harness -----------------------------------------------------------------------------------------------

def rich_run(store, tmp_path):
    """A run whose claims hold numbers (so altered and swapped numbers have trials) and direction words (so the weak-card fault applies)."""
    ctx = context(store, tmp_path)
    ind, base = ctx.indicator, ctx.baserate
    close, rsi = ind.values["close"], ind.values["rsi_14"]
    bull = bull_arg(ctx).model_copy(update={"claims": [
        claim("B1", f"The 5-day return is +1.50% and the close is {close:.2f} PKR, a positive sign.", [ind.id]),
        claim("B2", f"RSI(14) is {rsi:.1f} and the share of up windows is {base.values['share_up_pct']:.1f}%.", [ind.id, base.id])]})
    run = run_debate("OGDC", AS_OF, 2, FakeLLM([bull, bear_arg(ctx), judge_dec(ctx)]), dsettings(tmp_path), store, ctx=ctx)
    assert run.status == "ok"
    return run, ctx


def test_fault_injection_detects_the_intended_faults_and_the_role_swaps(store, tmp_path):
    run, ctx = rich_run(store, tmp_path)
    summaries, trials = selftest.fault_injection([(run, ctx)], dsettings(tmp_path), store)
    by = {s.fault: s for s in summaries}
    for fault in ("fabricated_id", "later_dated_id", "altered_number", "weak_card_for_direction", "dropped_verdict", "accepted_on_unsupported",
                  "move_outside_band", "direction_against_scores"):
        assert by[fault].trials > 0 and by[fault].detected == by[fault].trials, (fault, by[fault])
    # Prompt 7b (deliberate): the swapped-number faults were 0 % in Prompt 7; the role check now sees the ones whose numbers carry a quantity word
    assert by["swapped_numbers"].trials >= 1 and by["swapped_numbers"].detected == by["swapped_numbers"].trials
    assert by["swapped_first_two"].trials >= 1 and by["swapped_first_two"].detected <= by["swapped_first_two"].trials
    assert by["fabricated_id"].trials == 4 and by["dropped_verdict"].trials == 4 and by["move_outside_band"].trials == 1
    assert all(t.detected for t in trials if t.fault == "altered_number") and any(t.note for t in trials if t.fault == "altered_number")
    table = selftest.table(summaries)
    assert "| fabricated_id | 4 | 4 | 100% | 0 |" in table and "| swapped_numbers |" in table


def test_fault_injection_skips_what_does_not_apply_and_what_is_not_clean(store, tmp_path):
    run, ctx = plain_run(store, tmp_path, claims=("B1", "B2", "R1"))                           # R2 already lacks a verdict: that trial is not clean
    summaries, _ = selftest.fault_injection([(run, ctx)], dsettings(tmp_path), store, faults=("dropped_verdict", "altered_number", "weak_card_for_direction"))
    by = {s.fault: s for s in summaries}
    assert by["dropped_verdict"].trials == 3 and by["dropped_verdict"].skipped == 0                      # R2's verdict cannot be dropped: there is none
    assert by["altered_number"].trials == 0                                                             # the scripted claims hold no number
    assert by["weak_card_for_direction"].trials >= 1
    import app.faithfulness.selftest as mod
    no_store = mod.inject("later_dated_id", Transcript.of(run), ctx, None)
    assert len(no_store) == 1 and no_store[0][1] is None and no_store[0][2].startswith("n/a")


def test_the_selftest_command_runs_on_stored_runs(store, tmp_path, capsys):
    run, _ = rich_run(store, tmp_path)
    st = dsettings(tmp_path)
    DebateRepository(make_engine(st)).save(run)
    assert selftest.main([], settings=st, store=store) == 0
    out = capsys.readouterr().out
    assert "Fault injection at L0" in out and "| fabricated_id |" in out and "Not detected by design" in out and "nothing here shows that the layer improves accuracy" in out
    assert selftest.main(["--run-id", "nope"], settings=st, store=store) == 2


# --- the apply command -------------------------------------------------------------------------------------------------

def test_apply_adds_a_report_to_a_stored_run(store, tmp_path, capsys):
    run, _ = plain_run(store, tmp_path)
    st = dsettings(tmp_path)
    repo = DebateRepository(make_engine(st))
    repo.save(run)
    assert apply_cli.main(["--run-id", run.run_id, "--level", "L0"], settings=st, store=store) == 0
    assert "FAITHFULNESS  level L0" in capsys.readouterr().out
    back = repo.get(run.run_id)
    assert back.faithfulness is not None and back.final_prediction == back.prediction and back.plain_prediction == run.prediction
    assert apply_cli.main(["--run-id", "nope"], settings=st, store=store) == 2
    other = run.model_copy(update={"run_id": "other", "context_hash": "0" * 64})
    repo.save(other)
    assert apply_cli.main(["--run-id", "other", "--level", "L0"], settings=st, store=store) == 2 and "refusing" in capsys.readouterr().err
    assert apply_cli.main(["--run-id", "other", "--level", "L0", "--force", "--no-save"], settings=st, store=store) == 0
    assert repo.get("other").faithfulness is None                                                        # --no-save
    assert apply_cli.main(["--run-id", run.run_id, "--level", "L0", "--copy"], settings=st, store=store) == 0
    runs = repo.list("OGDC", 10)
    copies = [r for r in runs if r.run_id not in (run.run_id, "other")]
    assert len(copies) == 1 and copies[0].faithfulness is not None and any(f"copy of stored run {run.run_id}" in n for n in copies[0].faithfulness.notes)
    assert copies[0].prediction == run.prediction and repo.get(run.run_id).faithfulness.level == "L0"   # the original keeps its own report


# --- the label check -----------------------------------------------------------------------------------------------------

def test_the_label_check_reports_agreement_per_label_and_the_confusion_matrix(store, tmp_path, capsys):
    run, _ = plain_run(store, tmp_path)
    st = dsettings(tmp_path)
    DebateRepository(make_engine(st)).save(run)
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"claims": [{"run_id": run.run_id, "claim_id": "B1", "label": "supported", "reason": "r"},
                                             {"run_id": run.run_id, "claim_id": "R1", "label": "partly", "reason": "r"},
                                             {"run_id": run.run_id, "claim_id": "R2", "label": "unsupported", "reason": "r"}]}), encoding="utf-8")
    assert label_check.main(["--labels", str(labels), "--dry-run"], settings=st, llm=FakeLLM([]), store=store) == 0
    dry = capsys.readouterr().out
    assert "B1 [cites" in dry and "B3 [cites" in dry and "B4" not in dry and "token estimate" in dry and "claim-support-v2" in dry
    llm = FakeLLM([support({"B1": "supported", "B2": "unsupported", "B3": "supported"})])
    assert label_check.main(["--labels", str(labels)], settings=st, llm=llm, store=store) == 0
    out = capsys.readouterr().out
    assert "author vs the model: n = 3, answered 3" in out and "exact agreement 1/3 = 33%; within one step 2/3 = 67%" in out
    assert "confusion matrix (rows: human, columns: model)" in out and "| B3 (" in out
    per = {l.split()[0]: l for l in out.splitlines() if l.split() and l.split()[0] in ("supported", "partly", "unsupported") and "/" in l}
    assert "1/1 = 100%" in per["supported"] and "0/1 = 0%" in per["partly"] and "0/1 = 0%" in per["unsupported"]          # recall per label, not one rate
    assert len(llm.calls) == 1                                                                                       # three claims of one run: one call
