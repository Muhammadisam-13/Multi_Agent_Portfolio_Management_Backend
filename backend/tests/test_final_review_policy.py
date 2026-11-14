"""Final review (2026-11-14), part 2: the faithfulness policy.

A retry whose re-check lost a check (the L1 call failed, so grounding fell back to the L0 share) looked "improved" and was kept: the composite is a minimum over
the AVAILABLE checks, so losing a check can only raise it. Fixed: such a re-check is not comparable and the original is kept. Plus property checks: the composite
is the minimum of the available scores, confidence is never raised, a contested run is a hold.
"""

import random
from datetime import date

import pytest

from app.core.config import Settings
from app.faithfulness.pipeline import apply_layer, apply_policy, contested_outcome, lost_on_recheck
from app.faithfulness.report import CHECK_ORDER, CheckResult, composite_of
from app.llm import FakeLLM
from app.llm.errors import ProviderUnreachable
from app.schemas import Prediction
from tests.debate_helpers import bull_arg, dsettings, judge_dec, make_debate_store
from tests.faith_helpers import plain_run, support

# --- 1. a re-check that lost a check is not an improvement ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def dstore(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("final-review"))


def test_a_retry_whose_l1_recheck_failed_is_not_kept_and_confidence_is_still_lowered(dstore, tmp_path):
    run, ctx = plain_run(dstore, tmp_path)
    new_bull = bull_arg(ctx)
    new_bull = new_bull.model_copy(update={"claims": [c.model_copy(update={"text": c.text.rstrip(".") + ", suggesting a small edge."}) for c in new_bull.claims]})
    llm = FakeLLM([support({"B1": "partly", "B2": "unsupported", "R1": "partly", "R2": "partly"}), new_bull, judge_dec(ctx), ProviderUnreachable("down", "fake")])
    apply_layer(run, ctx, llm, dsettings(tmp_path), "L1", dstore)
    r = run.faithfulness
    assert r.retry_used and r.retry.composite_before == 0.5 and r.retry.composite_after == 0.8      # the L0 share of the failed re-check is higher...
    assert r.retry.kept == "original" and r.retry.outcome.startswith("re-check incomplete: grounding (L1)")   # ...but it is not comparable
    assert r.composite == 0.5 and r.checks["grounding"].details["l1_unavailable"] is None              # the kept checks are the first, complete ones
    assert run.final_prediction.confidence == 0.5 and run.plain_prediction.confidence == 0.55          # lowered to the composite, as without the retry


def _check(name, score, available=True, level="L0", l1_unavailable=None):
    return CheckResult(name=name, score=score if available else None, available=available, level=level, method="deterministic", definition="d",
                       reason_unavailable=None if available else "did not run", details={"l1_unavailable": l1_unavailable} if name == "grounding" else {})


def test_lost_on_recheck_names_every_check_that_ran_before_but_not_after():
    before = {"grounding": _check("grounding", 0.5, level="L1"), "alignment": _check("alignment", 1.0), "decision": _check("decision", 1.0),
              "consistency": _check("consistency", 0.6, level="L2")}
    after = {**before, "consistency": _check("consistency", None, available=False, level="L2")}
    assert lost_on_recheck(before, after) == ["consistency"]
    after = {**before, "grounding": _check("grounding", 0.8, level="L1", l1_unavailable="the call failed")}
    assert lost_on_recheck(before, after) == ["grounding (L1)"]
    assert lost_on_recheck(before, dict(before)) == []


# --- 2. properties of the policy -------------------------------------------------------------------------------------------------------

def test_the_composite_is_the_minimum_of_the_available_scores_and_ignores_the_rest():
    rnd = random.Random(7)
    for _ in range(300):
        checks, avail = {}, []
        for n in CHECK_ORDER:
            ok = rnd.random() < 0.7
            s = round(rnd.random(), 3)
            checks[n] = _check(n, s, available=ok)
            if ok:
                avail.append((s, n))
        comp, weakest = composite_of(checks)
        if not avail:
            assert comp is None and weakest is None
        else:
            assert comp == min(s for s, _ in avail) and checks[weakest].score == comp and checks[weakest].available


def _pred(direction, conf, abstained=False, move=None):
    move = 0.0 if abstained or direction == "flat" else (move if move is not None else (1.0 if direction == "up" else -1.0))
    return Prediction(ticker="OGDC", as_of=date(2026, 10, 30), horizon_days=2, direction="flat" if abstained else direction, expected_move_pct=move,
                      range_low_pct=-3.0, range_high_pct=3.0, confidence=0.0 if abstained else conf, abstained=abstained, cited_ids=["OGDC-IND-2026-10-30"])


def test_the_policy_never_raises_confidence_and_a_plain_abstention_stays_a_hold():
    rnd = random.Random(11)
    s = Settings(_env_file=None)
    for _ in range(500):
        plain = _pred(rnd.choice(["up", "down", "flat"]), round(rnd.random(), 2), abstained=rnd.random() < 0.25)
        current = _pred(rnd.choice(["up", "down", "flat"]), round(rnd.random(), 2), abstained=rnd.random() < 0.25)
        comp = rnd.choice([None, round(rnd.random(), 2)])
        final, _ = apply_policy(plain, current, comp, s)
        assert final.confidence <= plain.confidence + 1e-12
        if plain.abstained:
            assert final.abstained
        if comp is not None and comp < s.faith_abstain_threshold:
            assert final.abstained
        elif comp is not None and comp < s.faith_retry_threshold:
            assert final.confidence <= comp + 1e-12 or final.abstained


@pytest.mark.parametrize("policy", ["hold", "adopt"])
def test_a_contested_run_is_a_hold_under_the_default_and_never_above_the_plain_confidence(policy):
    s = Settings(_env_file=None, contested_policy=policy)
    plain, rechecked = _pred("down", 0.55), _pred("up", 0.45)
    final, _ = apply_policy(plain, rechecked, 0.75, s)
    contested, out, said = contested_outcome(plain, rechecked, final, s)
    assert contested and said
    if policy == "hold":
        assert out.abstained and out.confidence == 0.0 and out.direction == "flat"
    else:
        assert out.direction == "up" and out.confidence <= plain.confidence
    same, out2, said2 = contested_outcome(plain, _pred("down", 0.4), final, s)
    assert not same and said2 is None and out2 == final




def test_a_retry_with_a_lower_composite_is_not_kept(dstore, tmp_path):
    """Mutant M24 of the final review (keep a retry up to 0.2 below the original) survived every earlier test: no test had a retry that came out WORSE by a
    small margin. Plain: verdicts for 2 of 4 claims (alignment 0.5). Retried judge: the same 2 verdicts and a decisive id neither side raised (2 of 3
    consistency items pass: 0.5 x 2/3 = 0.33). The original is kept and the policy acts on its 0.5."""
    run, ctx = plain_run(dstore, tmp_path, claims=("B1", "B2"))
    unraised = next(s.item.id for s in ctx.selection.selected if s.item.id not in (ctx.indicator.id, ctx.baserate.id))
    llm = FakeLLM([judge_dec(ctx, claims=("B1", "B2"), decisive_evidence_ids=[unraised])])
    apply_layer(run, ctx, llm, dsettings(tmp_path), "L0", dstore)
    r = run.faithfulness
    assert r.retry.composite_before == 0.5 and r.retry.composite_after == pytest.approx(1 / 3, abs=1e-3)
    assert r.retry.kept == "original" and r.composite == 0.5 and run.final_prediction.confidence == 0.5


def test_a_retry_whose_recheck_left_the_retried_claims_unanswered_is_not_kept(dstore, tmp_path):
    """The second path to H1 (found while checking the fix): the L1 call ran but the model answered only the unchanged claims, so the retried claims counted at
    L0 alone (0.5 -> 0.8). The answered share fell (4 of 4 -> 2 of 4): not comparable, the original is kept."""
    run, ctx = plain_run(dstore, tmp_path)
    new_bull = bull_arg(ctx)
    new_bull = new_bull.model_copy(update={"claims": [c.model_copy(update={"text": c.text.rstrip(".") + ", suggesting a small edge."}) for c in new_bull.claims]})
    llm = FakeLLM([support({"B1": "partly", "B2": "unsupported", "R1": "partly", "R2": "partly"}), new_bull, judge_dec(ctx), support({"R9": "partly"})])
    apply_layer(run, ctx, llm, dsettings(tmp_path), "L1", dstore)
    r = run.faithfulness
    assert r.retry.composite_after == 0.8 and r.retry.kept == "original"
    assert r.retry.outcome.startswith("re-check incomplete: grounding (L1: 2 of 4 claims unanswered)")
    assert r.composite == 0.5 and run.final_prediction.confidence == 0.5


def test_lost_on_recheck_counts_a_lower_answered_share():
    g = lambda asked, answered: CheckResult(name="grounding", score=0.5, available=True, level="L1", method="mixed", definition="d",   # noqa: E731
                                            details={"l1_unavailable": None, "l1_asked": asked, "l1_answered": answered})
    assert lost_on_recheck({"grounding": g(4, 4)}, {"grounding": g(4, 3)}) == ["grounding (L1: 1 of 4 claims unanswered)"]
    assert lost_on_recheck({"grounding": g(4, 3)}, {"grounding": g(4, 3)}) == []         # no worse than the first check
    assert lost_on_recheck({"grounding": g(4, 4)}, {"grounding": g(2, 2)}) == []
