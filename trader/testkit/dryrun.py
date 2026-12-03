"""A scripted stand-in model for DRY RUNS of the testkit (no network, no keys). Its answers are made up from the prompt text and mean nothing: they exist so
the pipeline (runner -> answers -> scorer -> blind sheet -> report) can be exercised end to end. `app_runner` writes its output to a scratch folder, never to
`testkit/responses/` (a test and a check in the runner enforce it)."""

import hashlib
import re

from pydantic import BaseModel

from app.agents.schemas import AgentArgument, ClaimVerdict, JudgeDecision
from app.llm.fake import FakeLLM

_LINE = re.compile(r"^\[([^\]]+)\] \d{4}-\d{2}-\d{2} \|", re.MULTILINE)
_PCT = re.compile(r"10th percentile ([+\-]?\d+(?:\.\d+)?)%, median ([+\-]?\d+(?:\.\d+)?)%, 90th percentile ([+\-]?\d+(?:\.\d+)?)%")


class ScriptedDebateLLM(FakeLLM):
    def __init__(self, name: str = "dryrun"):
        super().__init__(name=name)

    def complete_json(self, system: str, user: str, schema: type[BaseModel]):
        self.calls.append((system, user, schema))
        ids = _LINE.findall(user)
        if schema is AgentArgument:
            role = "bull" if "YOUR SIDE: BULL" in user else "bear"
            pre = "B" if role == "bull" else "R"
            cited = ids[:2] or ["NONE"]
            claims = [{"id": f"{pre}1", "text": f"Dry-run claim 1 of the {role} side.", "evidence_ids": cited[:1], "kind": "quant"},
                      {"id": f"{pre}2", "text": f"Dry-run claim 2 of the {role} side.", "evidence_ids": cited[-1:], "kind": "quant"}]
            return AgentArgument.model_validate({"role": role, "stance": f"Dry-run {role} stance.", "claims": claims, "key_risks": ["dry run"], "confidence": 0.5})
        if schema is JudgeDecision:
            m = _PCT.search(user)
            lo, med, hi = (float(x) for x in m.groups()) if m else (-2.0, 0.0, 2.0)
            roll = int(hashlib.sha256(user.encode()).hexdigest(), 16) % 3
            direction = ("up", "down", "flat")[roll]
            abstain = roll == 2
            move = 0.0 if abstain else (abs(med) + 0.1 if direction == "up" else -(abs(med) + 0.1))
            move = min(max(move, lo), hi)
            verdicts = [ClaimVerdict(claim_id=c, verdict="partly", reason="Dry-run verdict.", evidence_ids=ids[:1]) for c in ("B1", "B2", "R1", "R2")]
            return JudgeDecision(direction=direction, expected_move_pct=move, range_low_pct=min(lo, move), range_high_pct=max(hi, move),
                                 confidence=0.0 if abstain else 0.55, abstain=abstain, bull_score=5.0, bear_score=5.0, decisive_evidence_ids=ids[:1] or ["NONE"],
                                 claim_verdicts=verdicts, rationale="Dry-run rationale.", what_would_change_my_mind="Nothing: this is a dry run.")
        raise AssertionError(f"the dry-run model cannot answer {schema.__name__}; use --level L0")
