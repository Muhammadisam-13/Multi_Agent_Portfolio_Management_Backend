"""Helpers for the faithfulness tests: a plain run on the synthetic store, scripted L1 answers, a token-counting fake."""

from app.agents.debate import run_debate
from app.agents.schemas import Claim, ClaimVerdict
from app.faithfulness.grounding import ClaimSupport, ClaimSupportBatch
from app.llm import FakeLLM
from app.llm.base import LLMMeta, LLMResult
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, judge_dec


def plain_run(store, tmp_path, **judge_over):
    """A finished plain debate (scripted bull, bear and judge; `judge_over` changes the judge's answer) and the context it saw."""
    ctx = context(store, tmp_path)
    run = run_debate("OGDC", AS_OF, 2, FakeLLM([bull_arg(ctx), bear_arg(ctx), judge_dec(ctx, **judge_over)]), dsettings(tmp_path), store, ctx=ctx)
    assert run.status == "ok"
    return run, ctx


def support(mapping: dict[str, str], reason: str = "the evidence says so") -> ClaimSupportBatch:
    return ClaimSupportBatch(verdicts=[ClaimSupport(claim_id=k, support=v, reason=reason) for k, v in mapping.items()])


def verdicts(ids, verdict="partly", evidence=()):
    return [ClaimVerdict(claim_id=i, verdict=verdict, reason="r", evidence_ids=list(evidence)) for i in ids]


def claim(id_, text, ids, kind="quant", **kw) -> Claim:
    return Claim(id=id_, text=text, evidence_ids=list(ids), kind=kind, **kw)


class CountingFake(FakeLLM):
    """A FakeLLM whose answers report tokens (100 prompt, 50 completion each), for the token accounting tests."""

    def complete_json_with_meta(self, system, user, schema):
        res = super().complete_json_with_meta(system, user, schema)
        return LLMResult(res.parsed, LLMMeta("fake", self.model, 100, 50, res.meta.latency_ms, 1, raw_text=res.meta.raw_text))
