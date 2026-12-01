"""The faithful pipeline (Prompt 7, D36): the plain debate, then the checks, one retry with feedback, then lower confidence or abstain.

    run_debate (unchanged)  ->  checks at the chosen level  ->  composite = weakest available score
        composite < FAITH_RETRY_THRESHOLD:  retry ONCE the single failing role (an agent, then the judge on the new case; or the judge) with a feedback
                                            block listing the concrete issues; re-check; keep the answer with the higher composite (ties: the retry)
        still < FAITH_RETRY_THRESHOLD:      confidence = min(confidence, composite)
        < FAITH_ABSTAIN_THRESHOLD:          abstain: direction flat, expected move 0, confidence 0, "hold: not enough reliable evidence"
    Prompt 7b: a kept retry whose direction differs from the plain debate's makes the run CONTESTED (CONTESTED_POLICY=hold: the final prediction is a hold;
    both predictions stay in the report); a retried side that only restates numbers cannot raise the composite; a token guard reserves the budget for L2
    and for a retry before starting them.
    The layer NEVER raises confidence: the final confidence is at most the plain one, and a plain abstention stays a hold (the retry can fix the record, not
    produce a call the first answer did not make). The plain prediction is never deleted: `run.prediction` and `run.plain_prediction` keep it,
    `run.final_prediction` is what the layer leaves, `run.faithfulness` is the report.

`apply_layer` works on any ok run plus its context, so the layer can also be applied later to a stored run (same store, same evidence: the context hash is
checked by the caller). A failure inside the layer never breaks the run: the report carries the error and the final prediction is the plain one.
"""

import time
from datetime import datetime, timezone

from app.agents.debate import DebateContext, StepFailed, build_debate_context, rerun_agent, rerun_judge, run_debate
from app.agents.schemas import AgentArgument, DebateRun, JudgeDecision, prediction_from
from app.agents.templates import load_template
from app.core.config import Settings
from app.evidence.store import EvidenceStore
from app.faithfulness.alignment import alignment_check
from app.faithfulness.decision import consistency_check, decision_check, failed_record, record_of
from app.faithfulness.flip import flip_check
from app.faithfulness.grounding import grounding_check, support_template
from app.faithfulness.guard import Need, TokenGuard, guard_for, l1_estimate, l2_need, retry_need
from app.faithfulness.report import (CHECK_ORDER, CONTESTED_REASON, HOLD_REASON, CallRecord, CheckResult, FaithfulnessReport, Issue, Level, RetryRecord,
                                     composite_of, level_rank)
from app.llm.base import LLM
from app.schemas import Prediction

ROLES = ("bull", "bear", "judge")


class Transcript:
    """The arguments and the decision the checks look at (the plain debate's, or the retried ones)."""

    def __init__(self, bull: AgentArgument, bear: AgentArgument, judge: JudgeDecision, bull_rebuttal: AgentArgument | None = None,
                 bear_rebuttal: AgentArgument | None = None):
        self.bull, self.bear, self.judge = bull, bear, judge
        self.bull_rebuttal, self.bear_rebuttal = bull_rebuttal, bear_rebuttal

    @property
    def arguments(self) -> list[AgentArgument]:
        return [a for a in (self.bull, self.bear, self.bull_rebuttal, self.bear_rebuttal) if a is not None]

    @property
    def rebuttals(self) -> list[AgentArgument]:
        return [a for a in (self.bull_rebuttal, self.bear_rebuttal) if a is not None]

    @classmethod
    def of(cls, run: DebateRun) -> "Transcript":
        return cls(run.bull, run.bear, run.judge, run.bull_rebuttal, run.bear_rebuttal)        # type: ignore[arg-type]


def run_checks(ctx: DebateContext, t: Transcript, settings: Settings, level: Level, llm: LLM | None, store=None,
               l1_cache: dict | None = None, guard: TokenGuard | None = None) -> tuple[dict[str, CheckResult], list[CallRecord]]:
    """Every check of the level. L2 checks that cannot run are reported as not available, never scored. With a `guard`, L2 is only started when its
    estimated cost fits in the budget left (all of it or none: no half-finished L2)."""
    calls: list[CallRecord] = []
    grounding, _, support = grounding_check(ctx, t.arguments, t.judge, settings, level, llm, store, l1_cache)
    if "call" in grounding.details:
        calls.append(CallRecord.model_validate(grounding.details["call"]))
        if guard is not None:
            guard.spend(calls)
    checks = {"grounding": grounding, "alignment": alignment_check(t.arguments, t.judge, settings, support, t.rebuttals), "decision": decision_check(t.judge, settings)}
    if level_rank(level) >= 2:
        if llm is None:
            for name in ("consistency", "flip"):
                checks[name] = CheckResult(name=name, available=False, level="L2", method="model_judged", definition="", reason_unavailable="L2 asked for but no model was given")
        else:
            need = l2_need(ctx, t.arguments, t.judge, settings)
            ok, why = guard.affords(need.tokens) if guard is not None else (True, "no guard")
            if guard is not None:
                guard.info.update({"l2_need": need.tokens, "l2_calls": need.calls, "l2_per_call": need.per_call, "l2_started": ok, "l2_note": "" if ok else why})
            if not ok:
                reason = (f"L2 was not started: it needs about {need.tokens:,} tokens ({need.calls} judge calls of about {need.per_call:,}) and {why}; "
                          f"nothing was spent on it")
                for name in ("consistency", "flip"):
                    checks[name] = CheckResult(name=name, available=False, level="L2", method="model_judged", definition="", reason_unavailable=reason)
            else:
                checks["consistency"], c = consistency_check(ctx, t.arguments, t.judge, settings, llm)
                calls += c
                checks["flip"], f = flip_check(ctx, t.arguments, t.judge, settings, llm)
                calls += f
                if guard is not None:
                    guard.spend(c + f)
    return checks, calls


def failing_role(checks: dict[str, CheckResult], weakest: str) -> str:
    """The single role to retry: for grounding, the side whose claims lose the most (the judge when only its own row fails); every other check is the judge's."""
    if weakest != "grounding":
        return "judge"
    deficit = {"bull": 0.0, "bear": 0.0}
    for row in checks["grounding"].details.get("rows", []):
        if row["role"] in deficit:
            deficit[row["role"]] += 1.0 - row["score"]
    if deficit["bull"] == 0 and deficit["bear"] == 0:
        return "judge"
    return "bull" if deficit["bull"] >= deficit["bear"] else "bear"


def feedback_for(role: str, checks: dict[str, CheckResult]) -> str:
    """The concrete issues of that role, one per line (fails first, then the model-judged 'partly' notes), for the retry prompt."""
    lines: list[str] = []
    for name in CHECK_ORDER:
        c = checks.get(name)
        if c is None:
            continue
        for i in c.issues:
            if i.role != role and not (role == "judge" and name in ("alignment", "decision", "consistency", "flip")):
                continue
            if i.severity == "fail" or i.code == "l1_partly":
                lines.append(f"- {i.line()}")
    head = {"bull": "Your earlier case had these problems. Rewrite it: cite only ids in the evidence, copy numbers exactly, put rules of thumb into assumption claims, "
                    "and do not use weak or no_history cards for a direction.",
            "bear": "Your earlier case had these problems. Rewrite it: cite only ids in the evidence, copy numbers exactly, put rules of thumb into assumption claims, "
                    "and do not use weak or no_history cards for a direction.",
            "judge": "Your earlier decision had these problems. Decide again: give exactly one verdict per claim id, accept no claim its evidence does not support, "
                     "name only shown ids as decisive, keep the expected move and range to the base rate or cited values, and keep direction, scores and confidence consistent."}
    return head[role] + "\n" + ("\n".join(lines) if lines else "- (no itemised issue; the weakest score was low)")


def hold(p: Prediction) -> Prediction:
    return Prediction(ticker=p.ticker, as_of=p.as_of, horizon_days=p.horizon_days, direction="flat", expected_move_pct=0.0, range_low_pct=min(p.range_low_pct, 0.0),
                      range_high_pct=max(p.range_high_pct, 0.0), confidence=0.0, abstained=True, cited_ids=list(p.cited_ids))


def apply_policy(plain: Prediction, current: Prediction, composite: float | None, settings: Settings) -> tuple[Prediction, list[str]]:
    """Lower confidence or abstain by the composite; never raise. Returns the final prediction and what was done, in words."""
    actions: list[str] = []
    final = current.model_copy()
    if composite is None:
        actions.append("no check was available: the prediction is left as it is")
    elif composite < settings.faith_abstain_threshold:
        if not final.abstained:
            final = hold(final)
            actions.append(f"composite {composite:.2f} is below the abstain threshold {settings.faith_abstain_threshold:g}: {HOLD_REASON}")
        else:
            actions.append(f"composite {composite:.2f} is below the abstain threshold {settings.faith_abstain_threshold:g}; the judge had already abstained")
    elif composite < settings.faith_retry_threshold and not final.abstained and final.confidence > composite:
        actions.append(f"composite {composite:.2f} is below the retry threshold {settings.faith_retry_threshold:g}: confidence lowered from {final.confidence:.2f} to {composite:.2f}")
        final = final.model_copy(update={"confidence": round(composite, 4)})
    if plain.abstained and not final.abstained:
        final = hold(final)
        actions.append("the plain debate abstained: the layer never raises confidence, so the final prediction stays a hold")
    elif final.confidence > plain.confidence:
        actions.append(f"confidence capped at the plain debate's {plain.confidence:.2f} (the layer never raises confidence)")
        final = final.model_copy(update={"confidence": plain.confidence})
    return final, actions


def thresholds_of(settings: Settings) -> dict[str, float]:
    return {"retry_threshold": settings.faith_retry_threshold, "abstain_threshold": settings.faith_abstain_threshold,
            "grounding_min": settings.faith_grounding_min, "alignment_min": settings.faith_alignment_min, "decision_min": settings.faith_decision_min,
            "consistency_min": settings.faith_consistency_min, "flip_min": settings.faith_flip_min, "consistency_runs": settings.faith_consistency_runs,
            "number_tolerance_pct": settings.faith_number_tolerance_pct, "close_score_gap": settings.faith_close_score_gap,
            "low_confidence": settings.faith_low_confidence, "large_score_gap": settings.faith_large_score_gap,
            "flip_control": 1.0 if settings.faith_flip_control else 0.0, "flip_move_change_pct": settings.faith_flip_move_change_pct}


def effective_direction(p: Prediction) -> str:
    """What a prediction says to do: "hold" for an abstention or a flat call, else its direction."""
    return "hold" if p.abstained or p.direction == "flat" else p.direction


def contested_outcome(plain: Prediction, rechecked: Prediction, final: Prediction, settings: Settings) -> tuple[bool, Prediction, str | None]:
    """A retry was KEPT: does it decide another direction than the plain debate? If so the run is contested; CONTESTED_POLICY=hold (default) makes the final
    prediction a hold (the plain and the re-checked predictions stay in the report), adopt keeps `final` (the re-checked answer after the usual policy).
    Returns (contested, final prediction, what was done in words). "Direction" is up, down or hold (an abstention or a flat call)."""
    p, c = effective_direction(plain), effective_direction(rechecked)
    if p == c:
        return False, final, None
    if settings.contested_policy == "hold":
        return True, hold(plain), f"{CONTESTED_REASON} (plain: {p}, re-checked: {c}); CONTESTED_POLICY=hold: the final prediction is a hold and both predictions are kept"
    return True, final, (f"{CONTESTED_REASON} (plain: {p}, re-checked: {c}); CONTESTED_POLICY=adopt: the re-checked answer is used "
                         f"(confidence still never above the plain one)")


def lost_on_recheck(before: dict[str, CheckResult], after: dict[str, CheckResult]) -> list[str]:
    """Checks that ran on the first check but not on the re-check (a check that is not available, or L1 grounding falling back to the L0 share).
    The composite is a minimum over the AVAILABLE checks, so a check that fails to run on the re-check can only raise it: such a re-check is not comparable."""
    lost = [n for n in CHECK_ORDER if n in before and before[n].available and before[n].score is not None
            and (n not in after or not after[n].available or after[n].score is None)]
    gb, ga = before.get("grounding"), after.get("grounding")
    if gb is not None and ga is not None and gb.level == "L1" and gb.details.get("l1_unavailable") is None:
        if ga.details.get("l1_unavailable") is not None:
            lost.append("grounding (L1)")
        else:                                   # the call ran but left claims unanswered: those count at L0 alone, which can only raise their score
            share = lambda d: (d.get("l1_answered", 0) / d["l1_asked"]) if d.get("l1_asked") else 1.0     # noqa: E731
            if share(ga.details) < share(gb.details):
                lost.append(f"grounding (L1: {ga.details.get('l1_asked', 0) - ga.details.get('l1_answered', 0)} of {ga.details.get('l1_asked', 0)} claims unanswered)")
    return lost


def informative_of(checks: dict[str, CheckResult]) -> dict:
    g = checks.get("grounding")
    return (g.details.get("informative") or {}) if g is not None else {}


def apply_layer(run: DebateRun, ctx: DebateContext, llm: LLM | None, settings: Settings, level: Level | None = None, store: EvidenceStore | None = None,
                guard: TokenGuard | None = None) -> DebateRun:
    """Check `run` (status ok) at `level`, retry once if needed, apply the policy; store the report and both predictions on the run. Returns the run.

    Prompt 7b: (1) a retry that ends in another direction than the plain debate is CONTESTED: under CONTESTED_POLICY=hold (default) the final prediction is a
    hold, with both predictions and every issue kept in the report; (2) a retried side whose new claims only restate numbers (no inference claim) cannot raise
    the composite and is not adopted; (3) a token guard reserves the budget before L2 and before a retry, and says what they need."""
    if run.status != "ok" or run.judge is None or run.bull is None or run.bear is None or run.prediction is None:
        return run
    level = level or settings.faith_level
    started = time.perf_counter()
    plain = run.prediction
    run.plain_prediction = plain
    t = Transcript.of(run)
    guard = guard if guard is not None else guard_for(settings, llm)
    notes: list[str] = []
    calls: list[CallRecord] = []
    checks: dict[str, CheckResult] = {}
    retry: RetryRecord | None = None
    retry_made = False
    retried: Prediction | None = None
    contested = False
    final = plain
    actions: list[str] = []
    error: str | None = None
    try:
        l1_cache: dict = {}
        checks, calls = run_checks(ctx, t, settings, level, llm, store, l1_cache, guard)
        composite, weakest = composite_of(checks)
        kept = t
        if composite is not None and composite < settings.faith_retry_threshold:
            if llm is None:
                notes.append("the composite is below the retry threshold but no model was given, so there was no retry")
            else:
                role = failing_role(checks, weakest)
                feedback = feedback_for(role, checks)
                l2 = Need(guard.info["l2_calls"], guard.info["l2_per_call"]) if guard.info.get("l2_started") else None
                need = retry_need(ctx, t.arguments, role, settings, level, l1_estimate(ctx, t.arguments, settings, store), l2)
                ok, why = guard.affords(need)
                guard.info.update({"retry_need": need, "retry_started": ok})
                steps: list[str] = []
                if not ok:
                    retry = RetryRecord(role=role, weakest_check=weakest, feedback=feedback, composite_before=composite, kept="original",
                                        outcome=f"skipped: the retry and its re-check need about {need:,} tokens and {why}")
                    notes.append(retry.outcome)
                else:
                    retry_made = True
                    try:
                        if role == "judge":
                            d, _, scratch = rerun_judge(llm, ctx, t.arguments, feedback=feedback, step="judge_retry")
                            calls.append(record_of(scratch))
                            steps.append("judge_retry")
                            t2 = Transcript(t.bull, t.bear, d, t.bull_rebuttal, t.bear_rebuttal)
                        else:
                            arg, scratch = rerun_agent(llm, ctx, role, feedback, getattr(t, role))
                            calls.append(record_of(scratch))
                            steps.append(f"{role}_retry")
                            t2 = Transcript(arg if role == "bull" else t.bull, arg if role == "bear" else t.bear, t.judge, t.bull_rebuttal, t.bear_rebuttal)
                            d, _, scratch = rerun_judge(llm, ctx, t2.arguments, step="judge_after_retry")
                            calls.append(record_of(scratch))
                            steps.append("judge_after_retry")
                            t2 = Transcript(t2.bull, t2.bear, d, t2.bull_rebuttal, t2.bear_rebuttal)
                            if t.rebuttals:
                                notes.append("the rebuttal round was kept as it was while the first-round case was retried")
                        guard.spend(calls[-len(steps):])
                        checks2, calls2 = run_checks(ctx, t2, settings, level, llm, store, l1_cache, guard)
                        calls += calls2
                        composite2, weakest2 = composite_of(checks2)
                        retried = prediction_from(t2.judge, ctx.ticker, ctx.as_of, ctx.horizon_days)
                        silent = role in ("bull", "bear") and informative_of(checks2).get(role) is False       # the retried side only restates numbers
                        capped = False
                        if silent and composite2 is not None and composite2 > composite:
                            composite2, capped = composite, True
                        lost = lost_on_recheck(checks, checks2)
                        better = composite2 is not None and composite2 >= composite and not silent and not lost
                        outcome = ("not improved: the retried side's claims only restate numbers (no inference claim), so the composite may not rise and the retry is not used"
                                   if silent else
                                   f"re-check incomplete: {', '.join(lost)} did not (fully) run on the re-check, so its composite is not comparable and the original is kept"
                                   if lost else "improved" if composite2 is not None and composite2 > composite
                                   else ("not improved" if composite2 is not None else "re-check unavailable"))
                        retry = RetryRecord(role=role, weakest_check=weakest, feedback=feedback, composite_before=composite, composite_after=composite2,
                                            kept="retry" if better else "original", steps=steps, outcome=outcome, prediction=retried, capped_by_informative=capped)
                        if better:
                            checks, composite, weakest, kept = checks2, composite2, weakest2, t2
                    except StepFailed as exc:
                        calls.append(failed_record(exc, exc.step))
                        retry = RetryRecord(role=role, weakest_check=weakest, feedback=feedback, composite_before=composite, kept="original", steps=steps,
                                            outcome=f"failed: {exc}")
        current = prediction_from(kept.judge, ctx.ticker, ctx.as_of, ctx.horizon_days)
        final, actions = apply_policy(plain, current, composite, settings)
        if kept is not t and not final.abstained:
            final = final.model_copy(update={"cited_ids": list(kept.judge.decisive_evidence_ids)})
        if kept is not t:
            contested, final, said = contested_outcome(plain, current, final, settings)
            if said:
                actions.append(said)
        elif retried is not None and kept is t and effective_direction(retried) != effective_direction(plain):
            notes.append(f"the retry would have decided {effective_direction(retried)} against the plain {effective_direction(plain)} but was not kept ({retry.outcome if retry is not None else 'its composite was not higher'})")
    except Exception as exc:                                                        # noqa: BLE001 - a bug in the layer must not lose the plain run
        error = f"{type(exc).__name__}: {exc}"
        composite, weakest = composite_of(checks) if checks else (None, None)
        final, actions = plain, [f"the layer failed ({error}); the plain prediction is the final one"]
    versions = {"claim_support": support_template().version, **{n: load_template(n).version for n in ("bull", "bear", "judge")}}
    inf = informative_of(checks)
    left, left_why = guard.remaining()
    token_guard = {**guard.info, "spent": guard.spent, "left": left, "limit_source": left_why}
    report = FaithfulnessReport(level=level, created_at=datetime.now(timezone.utc), model=getattr(llm, "model", "") or run.model, checks=checks,
                                composite=round(composite, 4) if composite is not None else None, composite_available=composite is not None, weakest=weakest,
                                retry_used=retry_made, retry=retry, actions=actions, plain_prediction=plain, final_prediction=final, retried_prediction=retried,
                                contested=contested, contested_reason=CONTESTED_REASON if contested else None,
                                contested_policy=settings.contested_policy if contested else None,
                                informative=inf.get("all") if inf else None, informative_note=inf.get("note") if inf else None, token_guard=token_guard,
                                thresholds=thresholds_of(settings), template_versions=versions, calls=calls,
                                prompt_tokens=sum(c.prompt_tokens or 0 for c in calls), completion_tokens=sum(c.completion_tokens or 0 for c in calls),
                                seconds=round(time.perf_counter() - started, 3), notes=notes, error=error)
    run.faithfulness, run.final_prediction = report, final
    return run


def run_faithful_debate(ticker: str, as_of, horizon_days: int, llm: LLM, settings: Settings, store: EvidenceStore, question: str | None = None,
                        rounds: int | None = None, level: Level | None = None, guard: TokenGuard | None = None) -> DebateRun:
    """The plain debate followed by the layer. Raises DebateInputError like `run_debate`; a failed debate comes back as such, without a report."""
    ctx = build_debate_context(store, ticker, as_of, horizon_days, settings, question)
    run = run_debate(ticker, as_of, horizon_days, llm, settings, store, question, rounds, ctx=ctx)
    if run.status == "ok":
        apply_layer(run, ctx, llm, settings, level, store, guard)
    return run


def context_matches(run: DebateRun, ctx: DebateContext) -> bool:
    """Whether a rebuilt context is the one the stored run saw (the same text, so the same ids)."""
    return run.context_hash == ctx.context_hash
