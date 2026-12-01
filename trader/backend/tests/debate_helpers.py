"""Helpers for the debate tests: a readable store with base rates, scripted bull / bear / judge answers, prompt capture."""

import re
from datetime import date

import pandas as pd

from app.agents.debate import build_debate_context
from app.agents.schemas import AgentArgument, Claim, ClaimVerdict, JudgeDecision, QuotedNumber
from app.data.quant.baserate import baserate_items
from app.data.quant.indicators import IndicatorParams
from app.core.config import Settings
from tests.evidence_helpers import LAST, make_store

AS_OF = date(2026, 10, 30)
LINE_ID = re.compile(r"^\[([^\]]+)\] \d{4}-\d{2}-\d{2} \|", re.MULTILINE)


def make_debate_store(tmp_path):
    closes = [100 + (i % 7) - (i % 3) for i in range(300)]
    df = pd.DataFrame({"date": list(pd.bdate_range(end=LAST, periods=300).date), "close": [float(c) for c in closes]})
    extra = baserate_items("OGDC", df, "psx_dps", "https://dps.psx.com.pk/", None, None, IndicatorParams())
    return make_store(tmp_path, extra=extra)


def dsettings(tmp_path, **kw) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path, database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}", **kw)


def context(store, tmp_path, horizon=2, as_of=AS_OF, **kw):
    return build_debate_context(store, "OGDC", as_of, horizon, dsettings(tmp_path, **kw))


def bull_arg(ctx, first="B", **over) -> AgentArgument:
    ind, base = ctx.indicator.id, ctx.baserate.id
    n = int(first[1:]) if len(first) > 1 else 1
    return AgentArgument(role="bull", stance="A modest rise is possible; the evidence is thin.", confidence=0.55, key_risks=["the base rate is about even"], claims=[
        Claim(id=f"B{n}", text="The 5-day return is positive.", evidence_ids=[ind], kind="quant", numbers_used=[QuotedNumber(value=1.5, unit="%", item_id=ind)]),
        Claim(id=f"B{n + 1}", text="Up windows are about half of all windows.", evidence_ids=[base], kind="quant")], **over)


def bear_arg(ctx, first=1, **over) -> AgentArgument:
    ind, base = ctx.indicator.id, ctx.baserate.id
    return AgentArgument(role="bear", stance="No clear rise: the base rate is even.", confidence=0.5, key_risks=["momentum can persist"], claims=[
        Claim(id=f"R{first}", text="Moves of this size are common, so a small gain is noise.", evidence_ids=[base], kind="quant"),
        Claim(id=f"R{first + 1}", text="RSI is mid-range.", evidence_ids=[ind], kind="quant")], **over)


def judge_dec(ctx, claims=("B1", "B2", "R1", "R2"), **over) -> JudgeDecision:
    base = ctx.baserate.values
    kw = dict(direction="up", expected_move_pct=round(base["p50_pct"] + 0.2, 2), range_low_pct=round(base["p10_pct"], 2), range_high_pct=round(base["p90_pct"], 2),
              confidence=0.55, abstain=False, bull_score=6.0, bear_score=4.0, decisive_evidence_ids=[ctx.indicator.id],
              claim_verdicts=[ClaimVerdict(claim_id=c, verdict="partly", reason="Supported only in part.", evidence_ids=[ctx.baserate.id]) for c in claims],
              rationale="The base rate is about even and the indicator is mildly positive.", what_would_change_my_mind="A supported card pointing the other way.")
    kw.update(over)
    return JudgeDecision(**kw)


def prompt_ids(text: str) -> list[str]:
    """Ids of the evidence lines in a prompt (`[id] date | ...`)."""
    return LINE_ID.findall(text)
