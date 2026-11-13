"""Helpers for the faithfulness tests: a plain run on the synthetic store, scripted L1 answers, a token-counting fake."""

import re

from app.agents.debate import run_debate
from app.agents.schemas import Claim, ClaimVerdict
from app.faithfulness.grounding import ClaimAnalysis, ClaimAnalysisBatch, Statement
from app.llm import FakeLLM
from app.llm.base import LLMMeta, LLMResult
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, judge_dec


def plain_run(store, tmp_path, **judge_over):
    """A finished plain debate (scripted bull, bear and judge; `judge_over` changes the judge's answer) and the context it saw."""
    ctx = context(store, tmp_path)
    run = run_debate("OGDC", AS_OF, 2, FakeLLM([bull_arg(ctx), bear_arg(ctx), judge_dec(ctx, **judge_over)]), dsettings(tmp_path), store, ctx=ctx)
    assert run.status == "ok"
    return run, ctx


_CLAIM_LINE = re.compile(r"^(\S+) \[cites ([^\]]+)\]: (.*)$", re.MULTILINE)
_EVIDENCE_LINE = re.compile(r"^\[([^\]]+)\] \d{4}-\d{2}-\d{2} \| [^|]* \| [^|]* \| (.*)$", re.MULTILINE)


class SupportScript:
    """A scripted answer for the claim-support call (Prompt 7b). FakeLLM calls it with the prompt, so the facts QUOTE the evidence the prompt really shows:
    supported = a quoted fact and an inference that follows; partly = a quoted fact and an inference that needs an assumption; unsupported = a fact with no quote ("none").
    A claim id in `mapping` that the prompt does not ask about is answered anyway (the check must ignore it)."""

    def __init__(self, mapping: dict[str, str], inference: str = "needs_assumption"):
        self.mapping, self.inference = mapping, inference

    def __call__(self, system, user, schema) -> ClaimAnalysisBatch:
        quotes = {i: t.split(" | fields:")[0][:50].strip() for i, t in _EVIDENCE_LINE.findall(user)}
        asked = {cid: cited.split(", ")[0] for cid, cited, _ in _CLAIM_LINE.findall(user)}
        out = []
        for cid, label in self.mapping.items():
            quote = quotes.get(asked.get(cid, ""), "") or "the evidence"
            fact = Statement(text="the numbers in the claim", type="fact", evidence=quote if label != "unsupported" else "none")
            sts = [fact]
            if label == "partly":
                sts.append(Statement(text="the conclusion drawn", type="inference", evidence="the numbers", follows=self.inference))
            elif label == "supported":
                sts.append(Statement(text="the conclusion drawn", type="inference", evidence="the numbers", follows="yes"))
            out.append(ClaimAnalysis(claim_id=cid, statements=sts))
        return ClaimAnalysisBatch(claims=out)


def support(mapping: dict[str, str], reason: str = "unused") -> SupportScript:
    """Scripted claim-support answer: {claim id: supported | partly | unsupported} (derived by the check's own rules from quoted facts and inferences)."""
    return SupportScript(mapping)


def verdicts(ids, verdict="partly", evidence=()):
    return [ClaimVerdict(claim_id=i, verdict=verdict, reason="r", evidence_ids=list(evidence)) for i in ids]


def claim(id_, text, ids, kind="quant", **kw) -> Claim:
    return Claim(id=id_, text=text, evidence_ids=list(ids), kind=kind, **kw)


class CountingFake(FakeLLM):
    """A FakeLLM whose answers report tokens (100 prompt, 50 completion each), for the token accounting tests."""

    def complete_json_with_meta(self, system, user, schema):
        res = super().complete_json_with_meta(system, user, schema)
        return LLMResult(res.parsed, LLMMeta("fake", self.model, 100, 50, res.meta.latency_ms, 1, raw_text=res.meta.raw_text))
