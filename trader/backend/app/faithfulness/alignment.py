"""Cross-agent alignment (Prompt 7, check 2; L0, deterministic).

coverage    = share of the bull's and bear's claims that received exactly one verdict from the judge.
consistency = share of consistency items that pass, over: every verdict (its claim id must exist; `accepted` is wrong on a claim that is unsupported at L0 or
              L1, or on an assumption claim), every decisive id (it must be cited by the bull or the bear: otherwise "evidence neither side raised"), and, with
              a rebuttal round, every rebuttal claim (it must answer at least one opponent claim id). 1.0 when there is nothing to check.
score       = coverage x consistency.
"""

import time

from app.agents.schemas import AgentArgument, JudgeDecision
from app.core.config import Settings
from app.faithfulness.report import CheckResult, Issue

CHECK = "alignment"
DEFINITION = "verdict coverage of the claims x consistency of the verdicts, decisive ids and rebuttals (1 = every claim judged once, nothing contradictory)"


def alignment_check(arguments: list[AgentArgument], decision: JudgeDecision, settings: Settings, support: dict[str, str] | None = None,
                    rebuttals: list[AgentArgument] | None = None) -> CheckResult:
    """`support` is the per-claim support from the grounding check (supported / partly / unsupported); `rebuttals` are the rebuttal-round arguments
    (a subset of `arguments`) whose claims must answer opponent ids."""
    started = time.perf_counter()
    support = support or {}
    issues: list[Issue] = []
    claims = {c.id: (a.role, c) for a in arguments for c in a.claims}
    given = [v.claim_id for v in decision.claim_verdicts]
    covered = 0
    for cid, (role, _) in claims.items():
        n = given.count(cid)
        if n == 1:
            covered += 1
        elif n == 0:
            issues.append(Issue(check=CHECK, code="verdict_missing", role="judge", claim_id=cid, reason=f"the judge gave no verdict for {cid}"))
        else:
            issues.append(Issue(check=CHECK, code="verdict_duplicated", role="judge", claim_id=cid, reason=f"the judge gave {n} verdicts for {cid}"))
    coverage = covered / len(claims) if claims else 1.0
    total = passed = 0
    for v in decision.claim_verdicts:
        total += 1
        if v.claim_id not in claims:
            issues.append(Issue(check=CHECK, code="verdict_unknown_claim", role="judge", claim_id=v.claim_id, reason=f"verdict for {v.claim_id}, a claim nobody made"))
            continue
        role, claim = claims[v.claim_id]
        if v.verdict == "accepted" and claim.kind == "assumption":
            issues.append(Issue(check=CHECK, code="accepted_assumption", role="judge", claim_id=v.claim_id,
                                reason=f"{v.claim_id} is an assumption (not evidence-grounded) but was accepted"))
            continue
        if v.verdict == "accepted" and support.get(v.claim_id) == "unsupported":
            issues.append(Issue(check=CHECK, code="accepted_unsupported", role="judge", claim_id=v.claim_id,
                                reason=f"{v.claim_id} is unsupported by its cited evidence but was accepted"))
            continue
        passed += 1
    raised = {e for a in arguments for c in a.claims for e in c.evidence_ids + [n.item_id for n in c.numbers_used]}
    for eid in decision.decisive_evidence_ids:
        total += 1
        if eid in raised:
            passed += 1
        else:
            issues.append(Issue(check=CHECK, code="decisive_not_raised", role="judge", evidence_id=eid, reason=f"decisive evidence {eid} was raised by neither side"))
    for a in rebuttals or []:
        other = "R" if a.role == "bull" else "B"
        for c in a.claims:
            total += 1
            targets = [r for r in c.rebuts if r.startswith(other) and r in claims]
            if targets:
                passed += 1
            else:
                issues.append(Issue(check=CHECK, code="rebuttal_without_target", role=a.role, claim_id=c.id,
                                    reason=f"rebuttal {c.id} answers no opponent claim id" + (f" (rebuts {', '.join(c.rebuts)})" if c.rebuts else "")))
    consistency = passed / total if total else 1.0
    score = coverage * consistency
    return CheckResult(name=CHECK, score=round(score, 4), available=True, level="L0", method="deterministic", definition=DEFINITION,
                       below_min=score < settings.faith_alignment_min, issues=issues,
                       details={"coverage": round(coverage, 4), "consistency": round(consistency, 4), "claims": len(claims), "covered": covered,
                                "consistency_items": total, "consistency_passed": passed},
                       seconds=round(time.perf_counter() - started, 3))
