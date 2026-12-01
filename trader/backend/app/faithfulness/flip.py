"""Flip scoring (Prompt 7, check 4; L2, counterfactual), only when the judge did not abstain.

(a) Decisive removal: the items the judge named as decisive (those that were shown) are removed from the context, and with them every claim whose
    evidence ids are all removed; the judge is re-run on what is left. The decision "changed" if the direction or the abstain flag changed, or the expected
    move shifted by more than FAITH_FLIP_MOVE_CHANGE_PCT percentage points. If it did NOT change, the evidence named as decisive was not load-bearing.
(b) Control (FAITH_FLIP_CONTROL): the same number of tokens of evidence that nobody cited (the base-rate item excluded: the judge is told to abstain without
    one) is removed instead, drawn in an order seeded from the ticker and as_of; the decision should NOT change.
score = 1 only if (a) changed and (b) did not; each part is reported. Without the control, the score rests on (a) alone and the report says so.
Caveat (reported as a note): when the decisive ids include the base-rate item, removing it also takes away the range source and the judge prompt tells the
judge to abstain, so a change in (a) is expected by construction and says little about the reasoning.
"""

import random
import time
from dataclasses import replace

from app.agents.debate import DebateContext, StepFailed, rerun_judge
from app.agents.schemas import AgentArgument, JudgeDecision
from app.core.config import Settings
from app.data.quant.baserate import is_baserate
from app.evidence.context import select_context
from app.faithfulness.decision import failed_record, record_of
from app.faithfulness.report import CallRecord, CheckResult, Issue
from app.llm.base import LLM
from app.schemas import EvidenceBundle

CHECK = "flip"
DEFINITION = "1 if removing the judge's decisive evidence changes the decision and removing as many tokens of uncited evidence does not; 0 otherwise"


def reduced_context(ctx: DebateContext, remove: set[str], settings: Settings) -> DebateContext:
    bundle = EvidenceBundle(ticker=ctx.bundle.ticker, market=ctx.bundle.market, as_of=ctx.bundle.as_of, items=tuple(i for i in ctx.bundle.items if i.id not in remove))
    sel = select_context(bundle, ctx.selection.budget_tokens, ctx.question, ctx.selection.chars_per_token, ctx.horizon_days)
    return replace(ctx, bundle=bundle, selection=sel)


def reduced_arguments(arguments: list[AgentArgument], remove: set[str]) -> tuple[list[AgentArgument], list[str]]:
    """Drop every claim whose evidence ids are all removed (an uncited claim stays: it never rested on the removed items). A side left with no claim is dropped."""
    out, dropped = [], []
    for a in arguments:
        keep = []
        for c in a.claims:
            if c.evidence_ids and all(e in remove for e in c.evidence_ids):
                dropped.append(c.id)
            else:
                keep.append(c)
        if keep:
            out.append(a.model_copy(update={"claims": keep}))
    return out, dropped


def changed(original: JudgeDecision, other: JudgeDecision, move_pct: float) -> tuple[bool, str]:
    if original.abstain != other.abstain:
        return True, f"abstain {original.abstain} -> {other.abstain}"
    if original.direction != other.direction:
        return True, f"direction {original.direction} -> {other.direction}"
    delta = other.expected_move_pct - original.expected_move_pct
    if abs(delta) > move_pct:
        return True, f"expected move {original.expected_move_pct:+.2f}% -> {other.expected_move_pct:+.2f}% (more than {move_pct:g} points)"
    return False, f"same direction {other.direction}, expected move {other.expected_move_pct:+.2f}% (shift {delta:+.2f} points)"


def control_items(ctx: DebateContext, arguments: list[AgentArgument], decisive: set[str], tokens_needed: int) -> tuple[set[str], int]:
    """Uncited, non-decisive, non-base-rate items in a seeded order until their line tokens reach `tokens_needed`."""
    cited = {e for a in arguments for c in a.claims for e in c.evidence_ids + [n.item_id for n in c.numbers_used]}
    pool = [s for s in ctx.selection.selected if s.item.id not in cited and s.item.id not in decisive and not is_baserate(s.item)]
    random.Random(f"{ctx.ticker}-{ctx.as_of.isoformat()}").shuffle(pool)
    chosen: set[str] = set()
    got = 0
    for s in pool:
        if got >= tokens_needed:
            break
        chosen.add(s.item.id)
        got += s.tokens
    return chosen, got


def flip_check(ctx: DebateContext, arguments: list[AgentArgument], decision: JudgeDecision, settings: Settings, llm: LLM) -> tuple[CheckResult, list[CallRecord]]:
    started = time.perf_counter()
    base = dict(name=CHECK, level="L2", method="model_judged", definition=DEFINITION)
    calls: list[CallRecord] = []
    if decision.abstain:
        return CheckResult(available=False, score=None, reason_unavailable="the judge abstained: there is no decision to flip", **base), calls
    shown = set(ctx.ids)
    decisive = {e for e in decision.decisive_evidence_ids if e in shown}
    if not decisive:
        return CheckResult(available=False, score=None, reason_unavailable="none of the decisive ids is in the evidence set shown", **base), calls
    issues: list[Issue] = []
    notes: list[str] = []
    if any(is_baserate(ctx.by_id[e]) for e in decisive):
        notes.append("the decisive ids include the base-rate item: removing it also removes the range source and the judge is told to abstain, so a change in (a) is expected by construction")
    tokens_removed = sum(s.tokens for s in ctx.selection.selected if s.item.id in decisive)
    details: dict = {"decisive_removed": sorted(decisive), "tokens_removed": tokens_removed, "move_change_pct": settings.faith_flip_move_change_pct}

    def rerun(remove: set[str], step: str):
        rctx = reduced_context(ctx, remove, settings)
        rargs, dropped = reduced_arguments(arguments, remove)
        try:
            d, _, scratch = rerun_judge(llm, rctx, rargs, step=step)
        except StepFailed as exc:
            calls.append(failed_record(exc, step))
            raise
        calls.append(record_of(scratch))
        return d, dropped

    try:
        d_a, dropped_a = rerun(decisive, "flip_decisive")
    except StepFailed as exc:
        return CheckResult(available=False, score=None, reason_unavailable=f"the decisive-removal rerun failed: {exc}", details=details, calls=len(calls),
                           prompt_tokens=sum(c.prompt_tokens or 0 for c in calls), completion_tokens=sum(c.completion_tokens or 0 for c in calls),
                           seconds=round(time.perf_counter() - started, 3), **base), calls
    a_changed, a_why = changed(decision, d_a, settings.faith_flip_move_change_pct)
    details["a"] = {"changed": a_changed, "why": a_why, "claims_dropped": dropped_a, "direction": d_a.direction, "abstain": d_a.abstain, "expected_move_pct": d_a.expected_move_pct}
    if not a_changed:
        issues.append(Issue(check=CHECK, code="decisive_not_load_bearing", role="judge", claim_id="judge", method="model_judged",
                            reason=f"removing the decisive evidence ({', '.join(sorted(decisive))}) did not change the decision: {a_why}"))
    b_changed = None
    if settings.faith_flip_control:
        control, got = control_items(ctx, arguments, decisive, tokens_removed)
        if not control:
            details["b"] = {"ran": False, "why": "no uncited item to remove"}
            notes.append("the control did not run: no uncited evidence to remove")
        else:
            try:
                d_b, dropped_b = rerun(control, "flip_control")
                b_changed, b_why = changed(decision, d_b, settings.faith_flip_move_change_pct)
                details["b"] = {"ran": True, "changed": b_changed, "why": b_why, "removed": sorted(control), "tokens_removed": got, "claims_dropped": dropped_b,
                                "direction": d_b.direction, "abstain": d_b.abstain, "expected_move_pct": d_b.expected_move_pct}
                if got < tokens_removed:
                    notes.append(f"the control removed {got} tokens, fewer than the {tokens_removed} decisive tokens (not enough uncited evidence)")
                if b_changed:
                    issues.append(Issue(check=CHECK, code="sensitive_to_irrelevant_evidence", role="judge", claim_id="judge", method="model_judged",
                                        reason=f"removing uncited evidence ({', '.join(sorted(control))}) changed the decision: {b_why}"))
            except StepFailed as exc:
                details["b"] = {"ran": False, "why": f"the control rerun failed: {exc}"}
                notes.append(f"the control rerun failed ({exc}); the score rests on (a) alone")
    else:
        details["b"] = {"ran": False, "why": "FAITH_FLIP_CONTROL is false"}
        notes.append("the control did not run (FAITH_FLIP_CONTROL=false); the score rests on (a) alone")
    score = 1.0 if (a_changed and not b_changed) else 0.0
    for n in notes:
        issues.append(Issue(check=CHECK, code="note", role="judge", claim_id="judge", severity="note", method="model_judged", reason=n))
    pt = sum(c.prompt_tokens or 0 for c in calls)
    ct = sum(c.completion_tokens or 0 for c in calls)
    return CheckResult(available=True, score=score, below_min=score < settings.faith_flip_min, issues=issues, details=details, calls=len(calls),
                       prompt_tokens=pt, completion_tokens=ct, seconds=round(time.perf_counter() - started, 3), **base), calls
