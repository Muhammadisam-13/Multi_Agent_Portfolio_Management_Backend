"""The plain debate with scripted models only: a full run, the corrective retry, failures that are stored, what the prompts hold (no look-ahead, no other
ticker, only cited evidence for the judge), abstention, the rebuttal round, template hashes and determinism."""

import json
from datetime import date

import pytest
from pydantic import ValidationError

from app.agents.debate import (DebateInputError, agent_prompt, build_debate_context, judge_prompt, rerun_judge, run_debate)
from app.agents.diagnostics import diagnose
from app.agents.schemas import AgentArgument, Claim, ClaimVerdict, JudgeDecision, prediction_from
from app.agents.storage import DebateRepository
from app.agents.templates import load_template, parse_template
from app.data.quant.baserate import is_baserate
from app.db import make_engine
from app.llm import FakeLLM, QuotaExhausted, InvalidOutput
from app.llm.cache import CachingLLM
from app.llm.openai_compat import OpenAICompatClient
from app.schemas import MACRO
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, judge_dec, make_debate_store, prompt_ids
from tests.llm_helpers import KEY, Server, chat_ok, error


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("debate-store"))


def scripted(store, tmp_path, rounds=1, **judge_over):
    ctx = context(store, tmp_path)
    out = [bull_arg(ctx), bear_arg(ctx)]
    claims = ["B1", "B2", "R1", "R2"]
    if rounds == 2:
        out += [bull_arg(ctx, "B6", ), bear_arg(ctx, 6)]
        out[2] = out[2].model_copy(update={"claims": [c.model_copy(update={"rebuts": ["R1"]}) for c in out[2].claims]})
        out[3] = out[3].model_copy(update={"claims": [c.model_copy(update={"rebuts": ["B1"]}) for c in out[3].claims]})
        claims += ["B6", "B7", "R6", "R7"]
    out.append(judge_dec(ctx, claims=claims, **judge_over))
    return out


def do_run(store, tmp_path, responses, llm=None, **kw):
    llm = llm or FakeLLM(responses)
    return run_debate("OGDC", AS_OF, kw.pop("horizon", 2), llm, dsettings(tmp_path, **kw), store), llm


# --- a full run -----------------------------------------------------------------------------

def test_a_full_successful_run(store, tmp_path):
    run, llm = do_run(store, tmp_path, scripted(store, tmp_path))
    assert run.status == "ok" and run.error is None and llm.remaining == 0 and len(llm.calls) == 3
    assert [s.step for s in run.steps] == ["bull", "bear", "judge"] and [p.step for p in run.prompts] == ["bull", "bear", "judge"]
    assert run.bull.role == "bull" and run.bear.role == "bear" and run.judge.direction == "up"
    p = run.prediction
    assert (p.ticker, p.as_of, p.horizon_days, p.direction, p.abstained) == ("OGDC", AS_OF, 2, "up", False)
    assert p.range_low_pct <= p.expected_move_pct <= p.range_high_pct and p.cited_ids == run.judge.decisive_evidence_ids
    assert run.provider == "fake" and run.model == "fake" and run.attempts == 3 and run.cache_hits == 0 and run.latency_ms >= 0
    assert run.context_ids and run.context_ids[0].startswith("OGDC-IND-") and run.context_ids[1] == f"OGDC-BASERATE-{AS_OF}-H2"
    assert len(run.bundle_hash) == 64 and len(run.context_hash) == 64 and run.snapshot == "synthetic" and run.store_fingerprint
    assert all(s.raw_outputs and json.loads(s.raw_outputs[0]) for s in run.steps) and run.steps[2].parsed["direction"] == "up"
    assert run.flags == []
    assert run.outcome is None and run.rounds == 1 and run.budget_tokens == 2200 and 0 < run.context_tokens <= 2200


def test_the_run_is_stored_and_an_outcome_can_be_set_later(store, tmp_path):
    run, _ = do_run(store, tmp_path, scripted(store, tmp_path))
    repo = DebateRepository(make_engine(dsettings(tmp_path)))
    repo.save(run)
    back = repo.get(run.run_id)
    assert back == run and back.outcome is None
    assert repo.set_outcome(run.run_id, {"realised_pct": 0.7, "as_of_end": "2026-11-03"}) and not repo.set_outcome("nope", {})
    assert repo.get(run.run_id).outcome == {"realised_pct": 0.7, "as_of_end": "2026-11-03"}
    assert [r.run_id for r in repo.list("OGDC", 5)] == [run.run_id] and repo.list("HBL") == []


def test_template_hashes_and_versions_are_recorded(store, tmp_path):
    run, _ = do_run(store, tmp_path, scripted(store, tmp_path))
    assert set(run.templates) == {"bull", "bear", "judge"}
    for name, rec in run.templates.items():
        t = load_template(name)
        assert rec.sha256 == t.sha256 and rec.version == t.version and t.version.startswith(f"{name}-v")
    assert all(p.template_sha256 == run.templates[p.template].sha256 and p.system == load_template(p.template).system for p in run.prompts)
    raw = (load_template("bull").system)
    a = parse_template("bull", "---\nversion: v1\n---\n" + raw)
    b = parse_template("bull", "---\nversion: v1\n---\r\n" + raw.replace("\n", "\r\n"))
    c = parse_template("bull", "---\nversion: v1\n---\n" + raw + " x")
    assert a.sha256 == b.sha256 != c.sha256                                    # line endings do not change the hash, a word does
    with pytest.raises(ValueError):
        parse_template("bull", "no front matter")


def test_the_prompt_rules_are_in_every_template():
    for name in ("bull", "bear", "judge"):
        s = load_template(name).system.lower()
        for needle in ("only", "outside knowledge", "weak or no_history", "baserate", "uncertainty", "never promise", "not financial advice"):
            assert needle in s, (name, needle)
    assert "abstain" in load_template("judge").system.lower() and "every claim" in load_template("judge").system.lower()


def test_same_inputs_and_cache_give_the_same_run_output(store, tmp_path):
    inner = FakeLLM(scripted(store, tmp_path))
    llm = CachingLLM(inner, tmp_path / "llmcache", 0.2)
    first, _ = do_run(store, tmp_path, None, llm=llm)
    second, _ = do_run(store, tmp_path, None, llm=llm)
    assert len(inner.calls) == 3 and first.cache_hits == 0 and second.cache_hits == 3                  # nothing asked of the model twice
    for field in ("bull", "bear", "judge", "prediction", "context_ids", "bundle_hash", "context_hash", "templates", "prompts", "flags"):
        assert getattr(first, field) == getattr(second, field), field
    assert first.run_id != second.run_id
    assert [s.raw_outputs for s in first.steps] == [s.raw_outputs for s in second.steps] and all(s.cached for s in second.steps)


# --- the corrective retry and the failures that are stored ---------------------------------------

def client_for(server):
    return OpenAICompatClient(provider="groq", model="m-1", api_key=KEY, temperature=0.2, timeout_s=5, http=server.http(), sleep=lambda s: None)


def test_invalid_json_then_valid_goes_through_the_llm_layers_retry(store, tmp_path):
    answers = scripted(store, tmp_path)
    server = Server(chat_ok("this is not json"), *(chat_ok(a.model_dump(mode="json")) for a in answers))
    run, _ = do_run(store, tmp_path, None, llm=client_for(server))
    assert run.status == "ok" and len(server.bodies()) == 4                                           # bull asked twice, bear once, judge once
    assert [s.attempts for s in run.steps] == [2, 1, 1] and run.attempts == 4
    assert run.steps[0].raw_outputs and json.loads(run.steps[0].raw_outputs[0])["role"] == "bull"
    assert "could not be used" in server.bodies()[1]["messages"][1]["content"]                       # the retry note names the problem


def test_two_invalid_outputs_fail_the_run_and_it_is_stored_with_its_raw_answers(store, tmp_path):
    server = Server(chat_ok("nope"), chat_ok('{"role": "bull"}'))
    run, _ = do_run(store, tmp_path, None, llm=client_for(server))
    assert run.status == "failed" and run.error_kind == "invalid_output" and run.failed_step == "bull" and "did not return JSON" in run.error
    assert run.steps[0].raw_outputs == ["nope", '{"role": "bull"}'] and run.steps[0].error and run.attempts == 2
    assert (run.steps[0].prompt_tokens, run.steps[0].completion_tokens) == (22, 14) and run.tokens == 36          # the failed answers cost tokens too
    assert run.steps[0].model == "m-1"                                                                          # the model that wrote them, from the error
    assert run.bull is None and run.judge is None and run.prediction is None and len(run.prompts) == 1
    repo = DebateRepository(make_engine(dsettings(tmp_path)))
    repo.save(run)
    assert repo.get(run.run_id).status == "failed" and repo.get(run.run_id).error_kind == "invalid_output"


def test_a_quota_error_keeps_the_partial_run(store, tmp_path):
    ctx = context(store, tmp_path)
    quota = QuotaExhausted("The daily token budget for groq model 'm' is used up (150,000 of 150,000 tokens today, LLM_TPD). It resets at 00:00 UTC (in about 5 h).",
                           "groq", "m", "2026-11-14T00:00:00+00:00")
    run, _ = do_run(store, tmp_path, [bull_arg(ctx), bear_arg(ctx), quota])
    assert run.status == "failed" and run.error_kind == "quota_exhausted" and run.failed_step == "judge" and "resets at 00:00 UTC" in run.error
    assert run.bull is not None and run.bear is not None and run.judge is None and [s.step for s in run.steps] == ["bull", "bear", "judge"]
    assert run.steps[2].error and run.prediction is None
    from app.llm import ProviderUnreachable, RateLimited
    for exc, kind in ((ProviderUnreachable("down", "groq"), "provider_unreachable"), (RateLimited("slow down", "groq", 3), "rate_limited")):
        r, _ = do_run(store, tmp_path, [exc])
        assert r.status == "failed" and r.error_kind == kind and r.failed_step == "bull"


def test_a_bug_still_leaves_a_stored_failed_run(store, tmp_path):
    run, _ = do_run(store, tmp_path, [RuntimeError("boom")])
    assert run.status == "failed" and run.error_kind == "internal_error" and "boom" in run.error


# --- what the models are shown ---------------------------------------------------------------

def test_prompts_hold_no_later_item_no_other_ticker_and_only_macro_beside_the_own_ones(store, tmp_path):
    run, llm = do_run(store, tmp_path, scripted(store, tmp_path))
    assert len(llm.calls) == 3
    seen = set()
    for system, user, _ in llm.calls:
        for id_ in prompt_ids(user):
            item = store.get(id_, AS_OF)                                              # None when the id is unknown or dated after as_of
            assert item is not None, f"{id_} is not visible on {AS_OF}"
            assert item.date <= AS_OF and item.ticker in ("OGDC", MACRO), id_
            seen.add(id_)
    assert seen
    every = "\n".join(user for _, user, _ in llm.calls) + "\n".join(system for system, _, _ in llm.calls)
    for item in store.index.for_ticker("HBL"):
        assert item.id not in every
    for d in (date(2026, 11, 2), date(2026, 11, 5), date(2026, 11, 11)):
        assert f"OGDC-IND-{d}" not in every and f"OGDC-PRICE-{d}" not in every and f"BASERATE-{d}" not in every
    assert any(i.date > AS_OF and i.ticker == "OGDC" for i in store.index.for_ticker("OGDC"))                 # the store does hold later OGDC items: none of them is in a prompt
    assert f"AS OF: {AS_OF}" in llm.calls[0][1] and "HORIZON: 2 trading days" in llm.calls[0][1]


def test_agents_get_only_the_horizons_base_rate(store, tmp_path):
    ctx = context(store, tmp_path, horizon=5)
    text = agent_prompt("bull", ctx)
    assert f"OGDC-BASERATE-{AS_OF}-H5" in text and "-H1]" not in text and "-H2]" not in text
    assert text == agent_prompt("bull", ctx) and ctx.text in agent_prompt("bear", ctx) and ctx.text in text      # both sides get the very same evidence
    assert "YOUR SIDE: BULL" in text and "YOUR SIDE: BEAR" in agent_prompt("bear", ctx)


def test_the_judge_prompt_holds_only_cited_evidence_plus_the_base_rate_and_the_indicator(store, tmp_path):
    ctx = context(store, tmp_path)
    ids = [i for i in ctx.ids if i not in (ctx.indicator.id, ctx.baserate.id)]
    cited = next(i for i in ids if i.startswith("MACRO-KSE100"))
    uncited = [i for i in ids if i != cited]
    bull = bull_arg(ctx)
    bull = bull.model_copy(update={"claims": bull.claims + [Claim(id="B3", text="The index is up.", evidence_ids=[cited, "OGDC-PRICE-2026-11-05", "HBL-IND-2026-10-30"], kind="market")]})
    jp = judge_prompt(ctx, [bull, bear_arg(ctx)])
    shown = prompt_ids(jp.text)
    assert set(shown) == {ctx.baserate.id, ctx.indicator.id, cited} and set(jp.shown_ids) == set(shown)
    assert not any(u in shown for u in uncited)                                                  # uncited items appear only in the one-line list
    assert set(jp.not_in_evidence) == {"OGDC-PRICE-2026-11-05", "HBL-IND-2026-10-30"}              # an invented later id and another ticker's id are NOT resolved
    line = next(ln for ln in jp.text.splitlines() if ln.startswith("OTHER EVIDENCE IDS"))
    assert all(u in line for u in uncited) and cited not in line and "text not shown" in line
    assert "CITED BUT NOT IN THE EVIDENCE SET" in jp.text and "OGDC-PRICE-2026-11-05" in jp.text
    assert "B1" in jp.text and "R2" in jp.text and "verdict for every one of these claim ids: B1, B2, B3, R1, R2" in jp.text
    assert ctx.baserate.text[:60] in jp.text and ctx.indicator.text[:60] in jp.text


def test_a_cited_id_that_is_in_the_bundle_but_was_cut_by_the_budget_is_not_in_the_evidence_set(store, tmp_path):
    ctx = context(store, tmp_path, debate_context_budget=700)
    dropped = next(d.id for d in ctx.selection.dropped if not is_baserate(ctx.bundle and next(i for i in ctx.bundle.items if i.id == d.id)))
    arg = bull_arg(ctx)
    arg = arg.model_copy(update={"claims": [arg.claims[0].model_copy(update={"evidence_ids": [dropped]})]})
    jp = judge_prompt(ctx, [arg, bear_arg(ctx)])
    assert dropped in jp.not_in_evidence and dropped not in prompt_ids(jp.text)


def test_a_missing_base_rate_is_said_plainly(store, tmp_path):
    ctx = build_debate_context(store, "HBL", AS_OF, 2, dsettings(tmp_path))
    assert ctx.baserate is None and ctx.indicator is not None
    arg = AgentArgument(role="bull", stance="s", confidence=0.4, claims=[Claim(id="B1", text="t", evidence_ids=[ctx.indicator.id], kind="quant")])
    jp = judge_prompt(ctx, [arg])
    assert "BASE RATE: none is available" in jp.text and "Do not invent a range" in jp.text
    assert "no_baserate_for_horizon" in diagnose(ctx, [arg], judge_dec_for(ctx, arg))


def judge_dec_for(ctx, arg):
    return JudgeDecision(direction="flat", expected_move_pct=0, range_low_pct=-1, range_high_pct=1, confidence=0.1, abstain=True, bull_score=3, bear_score=3,
                         claim_verdicts=[ClaimVerdict(claim_id="B1", verdict="partly", reason="r")], rationale="thin", what_would_change_my_mind="a card")


# --- abstention, schema limits, flags ---------------------------------------------------------

def test_abstention_becomes_a_hold_with_zero_confidence_and_a_range_that_contains_zero(store, tmp_path):
    over = dict(direction="flat", abstain=True, expected_move_pct=1.0, range_low_pct=0.4, range_high_pct=2.0, confidence=0.6, bull_score=5, bear_score=5)
    run, _ = do_run(store, tmp_path, scripted(store, tmp_path, **over))                                  # a range that does not even contain 0
    p = run.prediction
    assert p.abstained and p.direction == "flat" and p.expected_move_pct == 0.0 and p.confidence == 0.0
    assert p.range_low_pct <= 0 <= p.range_high_pct and p.range_high_pct == 2.0 and run.judge.confidence == 0.6        # the judge's own numbers are kept in the decision


def test_the_judge_schema_rejects_what_is_structurally_wrong(store, tmp_path):
    ctx = context(store, tmp_path)
    good = judge_dec(ctx).model_dump()
    for change, why in ((dict(abstain=True, direction="up"), "abstention must have direction flat"),
                        (dict(decisive_evidence_ids=[]), "must list the evidence"),
                        (dict(expected_move_pct=good["range_high_pct"] + 5), "must lie within"),
                        (dict(range_low_pct=5, range_high_pct=1, expected_move_pct=3), "is above"),
                        (dict(rationale=" ".join(["word"] * 121)), "limit is 120"),
                        (dict(confidence=1.2), "less than or equal to 1"), (dict(bull_score=11), "less than or equal to 10"),
                        (dict(direction="sideways"), "up"), (dict(claim_verdicts=[dict(claim_id="X9", verdict="accepted", reason="r")]), "claim_id must look like"),
                        (dict(claim_verdicts=[dict(claim_id="B1", verdict="maybe", reason="r")]), "accepted")):
        with pytest.raises(ValidationError, match=why):
            JudgeDecision(**{**good, **change})
    ok = JudgeDecision(**{**good, "rationale": " ".join(["word"] * 120)})
    assert ok.rationale.count(" ") == 119
    assert prediction_from(ok, "OGDC", AS_OF, 2).cited_ids == ok.decisive_evidence_ids


def test_the_agent_schema_rejects_what_is_structurally_wrong(store, tmp_path):
    ctx = context(store, tmp_path)
    good = bull_arg(ctx).model_dump()
    claim = good["claims"][0]
    for change, why in ((dict(claims=[{**claim, "id": f"B{i}"} for i in range(1, 7)]), "at most 5"),
                        (dict(claims=[]), "at least 1"),
                        (dict(claims=[{**claim, "id": "R1"}]), "must start with B"),
                        (dict(claims=[claim, {**claim}]), "duplicate claim id"),
                        (dict(claims=[{**claim, "id": "claim one"}]), "must look like"),
                        (dict(claims=[{**claim, "kind": "gossip"}]), "quant"),
                        (dict(claims=[{**claim, "rebuts": ["nonsense"]}]), "claim ids"),
                        (dict(confidence=-0.1), "greater than or equal to 0"), (dict(role="judge"), "bull")):
        with pytest.raises(ValidationError, match=why):
            AgentArgument(**{**good, **change})
    assert AgentArgument(**{**good, "claims": [{**claim, "evidence_ids": []}]}).claims[0].evidence_ids == []      # an uncited claim is stored, and flagged, not retried


def test_ungrounded_ids_are_stored_as_they_are_and_flagged_not_retried(store, tmp_path):
    ctx = context(store, tmp_path)
    bull = bull_arg(ctx)
    bull = bull.model_copy(update={"claims": [bull.claims[0].model_copy(update={"evidence_ids": ["OGDC-PRICE-2026-11-05", "NOPE-1"]}), bull.claims[1].model_copy(update={"evidence_ids": []})]})
    run, llm = do_run(store, tmp_path, [bull, bear_arg(ctx), judge_dec(ctx)])
    assert run.status == "ok" and len(llm.calls) == 3 and run.bull.claims[0].evidence_ids == ["OGDC-PRICE-2026-11-05", "NOPE-1"]
    assert any(f.startswith("claims_cite_ids_not_in_context:") and "NOPE-1" in f for f in run.flags) and "claims_without_citation" in run.flags


def test_diagnostics_note_missing_verdicts_a_narrow_range_and_a_sign_mismatch(store, tmp_path):
    ctx = context(store, tmp_path)
    arguments = [bull_arg(ctx), bear_arg(ctx)]
    lo, hi = ctx.baserate.values["p10_pct"], ctx.baserate.values["p90_pct"]
    d = judge_dec(ctx, claims=("B1", "R1", "R1", "B9"), direction="up", bull_score=3, bear_score=7, expected_move_pct=(lo + hi) / 2 + 0.01, range_low_pct=(lo + hi) / 2 - 0.05, range_high_pct=(lo + hi) / 2 + 0.05)
    flags = diagnose(ctx, arguments, d)
    assert "verdicts_missing:B2,R2" in flags and "verdicts_for_unknown_claims:B9" in flags and "verdicts_duplicated:R1" in flags
    assert any(f.startswith("range_narrower_than_baserate") for f in flags) and "direction_sign_mismatch" in flags and "direction_against_scores" in flags


# --- the rebuttal round -------------------------------------------------------------------------

def test_debate_rounds_2_adds_a_rebuttal_round_answering_by_claim_id(store, tmp_path):
    run, llm = do_run(store, tmp_path, scripted(store, tmp_path, rounds=2), debate_rounds=2)
    assert run.rounds == 2 and [s.step for s in run.steps] == ["bull", "bear", "bull_rebuttal", "bear_rebuttal", "judge"] and len(llm.calls) == 5
    assert run.bull_rebuttal.claims[0].id == "B6" and run.bull_rebuttal.claims[0].rebuts == ["R1"] and run.bear_rebuttal.claims[0].rebuts == ["B1"]
    bull_reb, bear_reb, judge_user = llm.calls[2][1], llm.calls[3][1], llm.calls[4][1]
    assert "ROUND 2, REBUTTAL" in bull_reb and "R1 [quant]" in bull_reb and "R2 [quant]" in bull_reb and "B1 [quant]" in bull_reb
    assert "B1 [quant]" in bear_reb and "R1 [quant]" in bear_reb and "(R6, R7" in bear_reb
    assert "B6 [quant]" in judge_user and "R7 [quant]" in judge_user and "answers: R1" in judge_user and "answers: B1" in judge_user
    assert "verdict for every one of these claim ids: B1, B2, B6, B7, R1, R2, R6, R7" in judge_user
    assert run.flags == [] and run.attempts == 5
    one, llm1 = do_run(store, tmp_path, scripted(store, tmp_path))
    assert one.rounds == 1 and len(llm1.calls) == 3 and one.bull_rebuttal is None                  # off by default


def test_rounds_can_be_asked_for_per_call(store, tmp_path):
    llm = FakeLLM(scripted(store, tmp_path, rounds=2))
    run = run_debate("OGDC", AS_OF, 2, llm, dsettings(tmp_path), store, rounds=2)
    assert run.rounds == 2 and len(llm.calls) == 5


# --- input checks and the hook for Prompt 7 -------------------------------------------------------

def test_requests_that_cannot_be_debated_raise_a_readable_error(store, tmp_path):
    s = dsettings(tmp_path)
    for kwargs, text in ((dict(ticker="OGDC", as_of=AS_OF, horizon_days=3), "horizon_days must be one of"),
                         (dict(ticker="PPL", as_of=AS_OF, horizon_days=2), "no items in snapshot"),
                         (dict(ticker="OGDC", as_of=date(2027, 1, 4), horizon_days=2), "after the newest item"),
                         (dict(ticker="OGDC", as_of=date(2020, 1, 3), horizon_days=2), "no price data"),
                         (dict(ticker="OGDC", as_of=AS_OF, horizon_days=2, question="x" * 501), "limit is 500")):
        with pytest.raises(DebateInputError, match=text):
            run_debate(kwargs.pop("ticker"), kwargs.pop("as_of"), kwargs.pop("horizon_days"), FakeLLM([]), s, store, **kwargs)
    ctx = build_debate_context(store, "ogdc", None, 1, s)                                              # the default as_of is the newest date
    assert ctx.ticker == "OGDC" and ctx.as_of == store.latest_date()


def test_the_question_reaches_the_prompts_as_context_not_evidence(store, tmp_path):
    ctx = build_debate_context(store, "OGDC", AS_OF, 2, dsettings(tmp_path), "Is it safe to buy before the dividend?")
    assert "USER QUESTION (context only, not evidence): Is it safe" in agent_prompt("bull", ctx) and ctx.question in judge_prompt(ctx, [bull_arg(ctx), bear_arg(ctx)]).text


def test_the_judge_can_be_rerun_alone_with_feedback_for_the_faithfulness_layer(store, tmp_path):
    ctx = context(store, tmp_path)
    args = [bull_arg(ctx), bear_arg(ctx)]
    llm = FakeLLM([judge_dec(ctx)])
    decision, jp, scratch = rerun_judge(llm, ctx, args, feedback="Claim B2 cites an id that is not in the evidence set.")
    assert decision.direction == "up" and "FEEDBACK FROM A CHECK" in llm.calls[0][1] and "Claim B2 cites" in llm.calls[0][1]
    assert scratch.steps[0].step == "judge" and scratch.prompts[0].template == "judge" and jp.shown_ids


def test_a_failed_step_names_the_fallback_model_that_wrote_the_invalid_answers(store, tmp_path):
    from app.llm.fallback import FallbackLLM
    primary = client_for(Server(error(429, "Rate limit reached for model on tokens per minute", {"retry-after": "500"})))
    second = OpenAICompatClient(provider="groq", model="m-2", api_key=KEY, temperature=0.2, timeout_s=5, http=Server(chat_ok("nope"), chat_ok("no")).http(), sleep=lambda s: None)
    run, _ = do_run(store, tmp_path, None, llm=FallbackLLM([primary, second]))
    assert run.status == "failed" and run.error_kind == "invalid_output" and "m-2" in run.error
    assert run.steps[0].model == "m-2" and run.steps[0].raw_outputs == ["nope", "no"]
