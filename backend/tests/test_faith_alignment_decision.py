"""Cross-agent alignment (check 2) and decision consistency (check 3): the score maths, every rule with a passing and a failing case, the L2 consistency
maths and the cache bypass."""

import pytest

from app.agents.schemas import ClaimVerdict
from app.faithfulness.alignment import alignment_check
from app.faithfulness.decision import consistency_check, consistency_score, decision_check, decision_rules, same_decision, without_cache
from app.llm import FakeLLM
from app.llm.cache import CachingLLM
from tests.debate_helpers import bear_arg, bull_arg, context, dsettings, judge_dec, make_debate_store
from tests.faith_helpers import claim, verdicts


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("faith-align"))


@pytest.fixture
def ctx(store, tmp_path):
    return context(store, tmp_path)


def fails(c):
    return sorted(i.code for i in c.issues if i.severity == "fail")


# --- alignment ------------------------------------------------------------------------------------------

def test_full_coverage_and_consistent_verdicts_score_one(ctx, tmp_path):
    c = alignment_check([bull_arg(ctx), bear_arg(ctx)], judge_dec(ctx), dsettings(tmp_path))
    assert c.score == 1.0 and c.details["coverage"] == 1.0 and c.details["consistency"] == 1.0 and c.issues == [] and c.level == "L0"


def test_coverage_counts_claims_with_exactly_one_verdict(ctx, tmp_path):
    d = judge_dec(ctx, claims=("B1", "R1", "R1"))                                                  # B2 and R2 missing, R1 twice
    c = alignment_check([bull_arg(ctx), bear_arg(ctx)], d, dsettings(tmp_path))
    assert c.details["coverage"] == 0.25 and fails(c) == ["verdict_duplicated", "verdict_missing", "verdict_missing"]
    assert c.score == pytest.approx(0.25 * 1.0) and c.below_min


def test_consistency_items_each_fail_for_their_own_reason(ctx, tmp_path):
    st = dsettings(tmp_path)
    args = [bull_arg(ctx), bear_arg(ctx)]
    unknown = judge_dec(ctx, claims=("B1", "B2", "R1", "R2", "B9"))
    c = alignment_check(args, unknown, st)
    assert fails(c) == ["verdict_unknown_claim"] and c.details["coverage"] == 1.0 and c.details["consistency"] == pytest.approx(5 / 6, abs=1e-4)   # 5 verdicts + 1 decisive id
    accepted = judge_dec(ctx, claim_verdicts=verdicts(["B1", "B2", "R1", "R2"], "accepted"))
    c = alignment_check(args, accepted, st, support={"R1": "unsupported", "B2": "partly"})
    assert fails(c) == ["accepted_unsupported"] and c.issues[0].claim_id == "R1"
    bull = bull_arg(ctx)
    bull = bull.model_copy(update={"claims": bull.claims + [claim("B3", "RSI above 70 often precedes a pull-back.", [], kind="assumption")]})
    c = alignment_check([bull, bear_arg(ctx)], judge_dec(ctx, claim_verdicts=verdicts(["B1", "B2", "B3", "R1", "R2"], "accepted")), st)
    assert fails(c) == ["accepted_assumption"]
    stranger = judge_dec(ctx, decisive_evidence_ids=["MACRO-KSE100-2026-10-30"])                      # nobody cited it
    c = alignment_check(args, stranger, st)
    assert fails(c) == ["decisive_not_raised"] and c.issues[0].evidence_id == "MACRO-KSE100-2026-10-30" and c.score == pytest.approx(4 / 5)


def test_rebuttals_must_answer_an_opponent_claim(ctx, tmp_path):
    st = dsettings(tmp_path)
    bull_reb = bull_arg(ctx, "B6")
    bull_reb = bull_reb.model_copy(update={"claims": [bull_reb.claims[0].model_copy(update={"rebuts": ["R1"]}), bull_reb.claims[1].model_copy(update={"rebuts": ["B1"]})]})
    bear_reb = bear_arg(ctx, 6)                                                                    # no rebuts at all
    args = [bull_arg(ctx), bear_arg(ctx), bull_reb, bear_reb]
    d = judge_dec(ctx, claims=("B1", "B2", "R1", "R2", "B6", "B7", "R6", "R7"))
    c = alignment_check(args, d, st, rebuttals=[bull_reb, bear_reb])
    assert fails(c) == ["rebuttal_without_target"] * 3 and {i.claim_id for i in c.issues} == {"B7", "R6", "R7"}
    assert c.details["consistency_items"] == 8 + 1 + 4 and c.score == pytest.approx(1.0 * 10 / 13, abs=1e-4)
    ok = alignment_check(args, d, st, rebuttals=[bull_reb.model_copy(update={"claims": [bull_reb.claims[0]]})])
    assert fails(ok) == []


# --- decision rules ------------------------------------------------------------------------------------------

def test_a_consistent_decision_passes_every_rule(ctx, tmp_path):
    c = decision_check(judge_dec(ctx), dsettings(tmp_path))
    assert c.score == 1.0 and c.details["rules"] == 8 and c.details["failed"] == [] and c.issues == []


def test_each_decision_rule_has_a_failing_case(ctx, tmp_path):
    st = dsettings(tmp_path)
    base = judge_dec(ctx)

    def failed(**over):
        d = base.model_copy(update=over)
        return sorted(name for name, ok, _ in decision_rules(d, st) if not ok)

    assert failed(abstain=True, direction="flat", expected_move_pct=0.5) == ["abstain_flat_zero"]
    assert failed(direction="down", expected_move_pct=0.2, bull_score=3, bear_score=7) == ["move_sign"]
    assert failed(direction="up", bull_score=4, bear_score=6) == ["direction_vs_scores"]
    assert failed(bull_score=5, bear_score=4.5, confidence=0.6) == ["close_gap", "confidence_cap"]        # gap 0.5: too confident both ways (cap 0.55)
    assert failed(bull_score=5, bear_score=4.5, confidence=0.55) == ["close_gap"]
    assert failed(bull_score=5, bear_score=4.5, confidence=0.5) == []
    assert failed(bull_score=5, bear_score=4.5, abstain=True, direction="flat", expected_move_pct=0.0) == []
    assert failed(confidence=0.8, bull_score=6, bear_score=4) == ["confidence_cap"]                      # cap 0.5 + 0.2
    assert failed(abstain=True, direction="flat", expected_move_pct=0.0, bull_score=8, bear_score=2) == ["abstain_gap"]
    assert failed(rationale="The numbers favour the bear and a fall is likely.") == ["rationale_direction"]
    assert failed(direction="down", expected_move_pct=-0.5, bull_score=3, bear_score=7, rationale="Momentum is expected to rise.") == ["rationale_direction"]
    assert failed(abstain=True, direction="flat", expected_move_pct=0.0, bull_score=5, bear_score=5, rationale="The evidence clearly favours a rise.") == ["rationale_direction"]
    assert failed(rationale="The bull case rests on momentum; the bear's downside case is weaker.") == []    # ordinary wording is not a contradiction
    c = decision_check(base.model_copy(update={"direction": "up", "bull_score": 4, "bear_score": 6, "confidence": 0.9}), st)
    assert c.score == pytest.approx(6 / 8) and set(c.details["failed"]) == {"direction_vs_scores", "confidence_cap"} and all(i.role == "judge" for i in c.issues)
    move_in_range = [ok for name, ok, _ in decision_rules(base, st) if name == "move_in_range"]
    assert move_in_range == [True]


def test_decision_thresholds_come_from_settings(ctx, tmp_path):
    d = judge_dec(ctx, bull_score=6, bear_score=4, confidence=0.5)
    strict = dsettings(tmp_path, faith_close_score_gap=3.0, faith_low_confidence=0.3)
    assert "close_gap" in decision_check(d, strict).details["failed"] and decision_check(d, dsettings(tmp_path)).details["failed"] == []
    abst = judge_dec(ctx, abstain=True, direction="flat", expected_move_pct=0.0, bull_score=6, bear_score=4)
    assert decision_check(abst, dsettings(tmp_path, faith_large_score_gap=1.0)).details["failed"] == ["abstain_gap"]


# --- L2 consistency ------------------------------------------------------------------------------------------

def test_consistency_maths(ctx):
    d = judge_dec(ctx, expected_move_pct=0.0, range_low_pct=-2.0, range_high_pct=2.0)
    same = [d, d, d]
    assert consistency_score(d, same) == (1.0, 1.0, 0.0)
    other = d.model_copy(update={"direction": "down", "expected_move_pct": -1.0, "bull_score": 3, "bear_score": 7})
    score, agreement, spread = consistency_score(d, [d, d, other])
    assert agreement == pytest.approx(2 / 3) and spread == pytest.approx(1.0 / 4.0) and score == pytest.approx(2 / 3 * (1 - 0.5 * 0.25))
    wild = d.model_copy(update={"expected_move_pct": 2.0})
    score, agreement, spread = consistency_score(d, [wild, d.model_copy(update={"expected_move_pct": -2.0}), d])
    assert agreement == 1.0 and spread == pytest.approx(1.0) and score == pytest.approx(0.5)              # the spread is capped at the range width
    assert consistency_score(d, []) == (0.0, 0.0, 0.0)
    assert same_decision(d, d.model_copy(update={"confidence": 0.1})) and not same_decision(d, d.model_copy(update={"abstain": True, "direction": "flat", "expected_move_pct": 0.0}))


def test_consistency_reruns_use_the_variants_and_bypass_the_cache_once(ctx, tmp_path):
    st = dsettings(tmp_path, faith_consistency_runs=3)
    args = [bull_arg(ctx), bear_arg(ctx)]
    d = judge_dec(ctx)
    inner = FakeLLM([d, d, d.model_copy(update={"direction": "down", "expected_move_pct": -0.5, "bull_score": 3, "bear_score": 7})])
    llm = CachingLLM(inner, tmp_path / "cache", 0.2)
    c, calls = consistency_check(ctx, args, d, st, llm)
    assert c.available and c.details["completed"] == 3 and c.details["agreement"] == pytest.approx(2 / 3, abs=1e-4) and len(calls) == 3
    assert [x["same"] for x in c.details["reruns"]] == [True, True, False] and [x.step for x in calls] == ["consistency_1", "consistency_2", "consistency_3"]
    first, second, third = (u for _, u, _ in inner.calls)
    assert first.endswith("Reply with the JSON object now.") and "B1 [quant]" in first                           # variant 0: the plain judge prompt
    assert "Answer with the JSON object only." in second and "Return the JSON object and nothing else." in third
    assert third.index("BEAR CLAIMS") < third.index("BULL CLAIMS") < len(third) and first.index("BULL CLAIMS") < first.index("BEAR CLAIMS")
    assert sorted(x for x in ("B1", "B2", "R1", "R2") if x in second) == ["B1", "B2", "R1", "R2"]
    assert [i.code for i in c.issues] == ["direction_unstable"] and c.method == "model_judged" and c.level == "L2"
    assert without_cache(llm) is inner and without_cache(inner) is inner


def test_a_failed_rerun_is_reported_not_scored(ctx, tmp_path):
    st = dsettings(tmp_path, faith_consistency_runs=2)
    d = judge_dec(ctx)
    c, calls = consistency_check(ctx, [bull_arg(ctx), bear_arg(ctx)], d, st, FakeLLM([RuntimeError("boom")]))
    assert not c.available and c.score is None and "no rerun completed" in c.reason_unavailable and len(calls) == 1 and calls[0].error
    c2, calls2 = consistency_check(ctx, [bull_arg(ctx), bear_arg(ctx)], d, st, FakeLLM([d, RuntimeError("boom")]))
    assert c2.available and c2.details["completed"] == 1 and c2.score == 1.0 and "rerun_failed" in [i.code for i in c2.issues]
