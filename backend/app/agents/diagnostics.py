"""Flags computed AFTER a debate, stored on the run and never blocking it (D35).

The plain debate checks the schema only. These are cheap structural observations that Prompt 7's checks will do properly (docs/faithfulness.md); they are
kept here so a stored run already says where it looks off. Every threshold is an assumption written down in D35.
"""

from app.agents.schemas import AgentArgument, JudgeDecision

RANGE_NARROW_FRACTION = 0.5           # a range narrower than this share of the base rate's 10th-to-90th spread is flagged
ABSTAIN_GAP_FLAG = 3.0                # an abstention with scores this far apart looks like a refusal to decide


def diagnose(ctx, arguments: list[AgentArgument], d: JudgeDecision) -> list[str]:
    flags: list[str] = []
    claim_ids = [c.id for a in arguments for c in a.claims]
    given = [v.claim_id for v in d.claim_verdicts]
    missing = [c for c in claim_ids if c not in given]
    unknown = sorted({g for g in given if g not in claim_ids})
    dupes = sorted({g for g in given if given.count(g) > 1})
    if missing:
        flags.append("verdicts_missing:" + ",".join(missing))
    if unknown:
        flags.append("verdicts_for_unknown_claims:" + ",".join(unknown))
    if dupes:
        flags.append("verdicts_duplicated:" + ",".join(dupes))
    if (d.direction == "up" and d.expected_move_pct <= 0) or (d.direction == "down" and d.expected_move_pct >= 0):
        flags.append("direction_sign_mismatch")
    if not d.abstain and ((d.direction == "up" and d.bear_score >= d.bull_score) or (d.direction == "down" and d.bull_score >= d.bear_score)):
        flags.append("direction_against_scores")
    if d.abstain and abs(d.bull_score - d.bear_score) >= ABSTAIN_GAP_FLAG:
        flags.append("abstained_despite_large_score_gap")
    base = ctx.baserate
    if base is None or not base.values:
        flags.append("no_baserate_for_horizon")
    else:
        lo, hi = base.values["p10_pct"], base.values["p90_pct"]
        if (d.range_high_pct - d.range_low_pct) < RANGE_NARROW_FRACTION * (hi - lo):
            flags.append(f"range_narrower_than_baserate({d.range_low_pct:g}..{d.range_high_pct:g} vs {lo:g}..{hi:g})")
        if not (lo <= d.expected_move_pct <= hi):
            flags.append(f"expected_move_outside_baserate_p10_p90({d.expected_move_pct:g} vs {lo:g}..{hi:g})")
    shown = set(ctx.ids)
    stray = sorted({e for a in arguments for c in a.claims for e in c.evidence_ids if e not in shown})
    if stray:
        flags.append("claims_cite_ids_not_in_context:" + ",".join(stray[:8]) + ("..." if len(stray) > 8 else ""))
    if any(not c.evidence_ids for a in arguments for c in a.claims):
        flags.append("claims_without_citation")
    return flags
