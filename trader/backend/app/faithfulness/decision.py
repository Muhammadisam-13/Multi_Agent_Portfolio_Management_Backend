"""Decision consistency (Prompt 7, check 3).

L0 (deterministic): eight rules on the judge's decision; score = rules passed / rules checked.
  abstain_flat_zero      abstain => direction flat and expected move 0
  move_sign              up => expected move > 0; down => expected move < 0
  move_in_range          range_low <= expected move <= range_high (the schema enforces it; kept so the table is complete)
  direction_vs_scores    up => bull_score > bear_score; down => bear_score > bull_score
  close_gap              |bull_score - bear_score| < FAITH_CLOSE_SCORE_GAP => abstain, or confidence <= FAITH_LOW_CONFIDENCE
  confidence_cap         not abstaining => confidence <= 0.5 + |bull_score - bear_score| / 10
  abstain_gap            abstain => |bull_score - bear_score| < FAITH_LARGE_SCORE_GAP
  rationale_direction    the rationale does not say the opposite of the direction (a small fixed lexicon; false negatives are likely, false positives rare)

L2 (model calls): the judge is re-run k times on the same inputs (the first on the identical prompt with the answer cache bypassed, the others with the claims
shuffled and the closing instruction paraphrased). agreement = share of reruns with the same direction and abstain flag as the original; spread = (max - min of
the expected moves over the original and the reruns) / (the original range width). score = agreement x (1 - 0.5 x min(1, spread)).
"""

import re
import time

from app.agents.debate import DebateContext, StepFailed, rerun_judge
from app.agents.schemas import AgentArgument, JudgeDecision
from app.core.config import Settings
from app.faithfulness.report import CallRecord, CheckResult, Issue
from app.llm.base import LLM

CHECK = "decision"
DEFINITION = "share of the decision-consistency rules that hold (direction, move sign, range, scores, confidence, abstain flag, rationale)"
CONSISTENCY = "consistency"
CONSISTENCY_DEFINITION = "agreement of k judge reruns with the original direction and abstain flag, reduced by the spread of the expected move relative to the range"

AGAINST_UP = re.compile(r"(favou?rs? the bear|bear case is stronger|bear (side )?wins|more likely to (fall|decline|drop)|lean(s|ing)? (down|bearish)|"
                        r"a (fall|decline|drop) is (more )?likely|expected to (fall|decline|drop)|downside is more (likely|probable))", re.I)
AGAINST_DOWN = re.compile(r"(favou?rs? the bull|bull case is stronger|bull (side )?wins|more likely to (rise|gain|climb)|lean(s|ing)? (up|bullish)|"
                          r"a (rise|gain|rally) is (more )?likely|expected to (rise|gain|climb)|upside is more (likely|probable))", re.I)
AGAINST_FLAT = re.compile(r"(clear(ly)? (favou?rs?|points to) (a )?(rise|fall|up|down)|strong(ly)? (favou?rs?|supports) (the )?(bull|bear))", re.I)


def decision_rules(d: JudgeDecision, settings: Settings) -> list[tuple[str, bool, str]]:
    """(rule, passed, reason when failed)."""
    gap = abs(d.bull_score - d.bear_score)
    rules: list[tuple[str, bool, str]] = []
    rules.append(("abstain_flat_zero", not d.abstain or (d.direction == "flat" and d.expected_move_pct == 0),
                  f"an abstention must be flat with expected move 0, got {d.direction} {d.expected_move_pct:+.2f}%"))
    rules.append(("move_sign", not ((d.direction == "up" and d.expected_move_pct <= 0) or (d.direction == "down" and d.expected_move_pct >= 0)),
                  f"direction {d.direction} with expected move {d.expected_move_pct:+.2f}%"))
    rules.append(("move_in_range", d.range_low_pct <= d.expected_move_pct <= d.range_high_pct,
                  f"expected move {d.expected_move_pct:+.2f}% outside [{d.range_low_pct:+.2f}%, {d.range_high_pct:+.2f}%]"))
    rules.append(("direction_vs_scores", d.abstain or not ((d.direction == "up" and d.bull_score <= d.bear_score) or (d.direction == "down" and d.bear_score <= d.bull_score)),
                  f"direction {d.direction} with bull_score {d.bull_score:g} and bear_score {d.bear_score:g}"))
    rules.append(("close_gap", d.abstain or gap >= settings.faith_close_score_gap or d.confidence <= settings.faith_low_confidence,
                  f"scores {d.bull_score:g} vs {d.bear_score:g} are within {settings.faith_close_score_gap:g} points but confidence is {d.confidence:.2f} without abstaining"))
    cap = 0.5 + gap / 10
    rules.append(("confidence_cap", d.abstain or d.confidence <= cap + 1e-9,
                  f"confidence {d.confidence:.2f} is above 0.5 + |score gap| / 10 = {cap:.2f}"))
    rules.append(("abstain_gap", not d.abstain or gap < settings.faith_large_score_gap,
                  f"abstained although the scores differ by {gap:g} points ({d.bull_score:g} vs {d.bear_score:g})"))
    text = d.rationale
    contra = (d.direction == "up" and AGAINST_UP.search(text)) or (d.direction == "down" and AGAINST_DOWN.search(text)) or \
             (d.direction == "flat" and AGAINST_FLAT.search(text))
    rules.append(("rationale_direction", not contra, f"the rationale says '{contra.group(0)}' but the direction is {d.direction}" if contra else ""))
    return rules


def decision_check(decision: JudgeDecision, settings: Settings) -> CheckResult:
    started = time.perf_counter()
    rules = decision_rules(decision, settings)
    issues = [Issue(check=CHECK, code=name, role="judge", claim_id="judge", reason=reason) for name, ok, reason in rules if not ok]
    passed = sum(1 for _, ok, _ in rules if ok)
    score = passed / len(rules)
    return CheckResult(name=CHECK, score=round(score, 4), available=True, level="L0", method="deterministic", definition=DEFINITION,
                       below_min=score < settings.faith_decision_min, issues=issues,
                       details={"rules": len(rules), "passed": passed, "failed": [name for name, ok, _ in rules if not ok]},
                       seconds=round(time.perf_counter() - started, 3))


# --- L2: consistency reruns -----------------------------------------------------------------------

def without_cache(llm: LLM) -> LLM:
    """The model behind an answer cache: a rerun on the identical prompt must reach the model, or it would only read the stored answer back."""
    inner = getattr(llm, "inner", None)
    return inner if inner is not None and hasattr(inner, "complete_json_with_meta") else llm


def record_of(scratch) -> CallRecord:
    s = scratch.steps[-1]
    return CallRecord(step=s.step, model=s.model, prompt_tokens=s.prompt_tokens, completion_tokens=s.completion_tokens, latency_ms=s.latency_ms, attempts=s.attempts,
                      cached=s.cached, raw_outputs=list(s.raw_outputs), parsed=s.parsed, error=s.error)


def failed_record(exc: StepFailed, step: str) -> CallRecord:
    """The record of a step that failed (its raw answers and tokens, when the error carried its scratch run)."""
    scratch = getattr(exc, "scratch", None)
    if scratch is not None and scratch.steps:
        return record_of(scratch)
    return CallRecord(step=step, error=str(exc))


def same_decision(a: JudgeDecision, b: JudgeDecision) -> bool:
    return a.direction == b.direction and a.abstain == b.abstain


def consistency_score(original: JudgeDecision, reruns: list[JudgeDecision]) -> tuple[float, float, float]:
    """(score, agreement, spread) as defined in the module docstring."""
    if not reruns:
        return 0.0, 0.0, 0.0
    agreement = sum(1 for r in reruns if same_decision(original, r)) / len(reruns)
    moves = [original.expected_move_pct] + [r.expected_move_pct for r in reruns]
    width = original.range_high_pct - original.range_low_pct
    spread = (max(moves) - min(moves)) / width if width > 0 else (0.0 if max(moves) == min(moves) else 1.0)
    return agreement * (1 - 0.5 * min(1.0, spread)), agreement, spread


def consistency_check(ctx: DebateContext, arguments: list[AgentArgument], decision: JudgeDecision, settings: Settings, llm: LLM,
                      k: int | None = None) -> tuple[CheckResult, list[CallRecord]]:
    started = time.perf_counter()
    k = k or settings.faith_consistency_runs
    reruns: list[JudgeDecision] = []
    calls: list[CallRecord] = []
    details: list[dict] = []
    failure: str | None = None
    for n in range(k):
        model = without_cache(llm) if n == 0 else llm
        try:
            d, _, scratch = rerun_judge(model, ctx, arguments, step=f"consistency_{n + 1}", variant=n)
        except StepFailed as exc:
            calls.append(failed_record(exc, f"consistency_{n + 1}"))
            failure = str(exc)
            break
        calls.append(record_of(scratch))
        reruns.append(d)
        details.append({"variant": n, "direction": d.direction, "abstain": d.abstain, "expected_move_pct": d.expected_move_pct, "confidence": d.confidence,
                        "bull_score": d.bull_score, "bear_score": d.bear_score, "same": same_decision(decision, d)})
    pt = sum(c.prompt_tokens or 0 for c in calls)
    ct = sum(c.completion_tokens or 0 for c in calls)
    base = dict(name=CONSISTENCY, level="L2", method="model_judged", definition=CONSISTENCY_DEFINITION, calls=len(calls), prompt_tokens=pt, completion_tokens=ct,
                seconds=round(time.perf_counter() - started, 3))
    if not reruns:
        return CheckResult(available=False, score=None, reason_unavailable=f"no rerun completed ({failure})", details={"reruns": details, "asked": k}, **base), calls
    score, agreement, spread = consistency_score(decision, reruns)
    issues = []
    if agreement < 1:
        issues.append(Issue(check=CONSISTENCY, code="direction_unstable", role="judge", claim_id="judge", method="model_judged",
                            reason=f"{sum(1 for r in reruns if not same_decision(decision, r))} of {len(reruns)} reruns gave another direction or abstain flag"))
    if spread > 0.5:
        issues.append(Issue(check=CONSISTENCY, code="move_unstable", role="judge", claim_id="judge", method="model_judged",
                            reason=f"the expected move varied by {spread:.0%} of the range across the reruns"))
    if failure:
        issues.append(Issue(check=CONSISTENCY, code="rerun_failed", role="judge", claim_id="judge", severity="note", method="model_judged",
                            reason=f"only {len(reruns)} of {k} reruns completed: {failure}"))
    return CheckResult(available=True, score=round(score, 4), below_min=score < settings.faith_consistency_min, issues=issues,
                       details={"reruns": details, "asked": k, "completed": len(reruns), "agreement": round(agreement, 4), "spread": round(spread, 4),
                                "original": {"direction": decision.direction, "abstain": decision.abstain, "expected_move_pct": decision.expected_move_pct},
                                "note": "rerun 1 is the identical prompt with the answer cache bypassed; the others shuffle the claims and paraphrase the closing line"},
                       **base), calls
