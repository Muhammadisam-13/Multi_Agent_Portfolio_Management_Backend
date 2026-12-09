"""Q2 Analysis as an advisor, as a service (advisor build plan B4b, docs/advisor/advisor-stock.md, D50): the options from code, the debates of the
stock and its candidates, the options again with the debate views, the advice counterfactual and the checked explanation. The route
(`app/api/advisor.py`) runs `run_stock_debates_and_explain` in a background job; this module holds no web code.

Debates (`debate_rounds`, shared with the starter):
  * the stock first, then the candidates the plan names in `to_debate`, each a STORED run first with /suggest's reuse rule (status ok, the same
    ticker, as_of, horizon and level, current templates, made WITHOUT a question, and the same evidence: its bundle_hash equals the hash of the
    bundle the debate would read now);
  * otherwise a NEW debate, at most ADVISOR_STOCK_MAX_NEW_DEBATES per question (the stock included; stored runs do not count), at
    ADVISOR_STOCK_DEBATE_LEVEL (L2) over ADVISOR_STOCK_DEBATE_HORIZON_DAYS (5);
  * `build_stock` again with the views; a candidate whose debate fails is not offered and the next one is named in `to_debate`, debated in the next
    round under the same cap. The risk level and goal never start a debate: a debate depends only on the stock, the date, the horizon and the level.
Seconds per stage are recorded in `timings_s` and logged.
"""

from __future__ import annotations

import logging
import time
from typing import Literal

from pydantic import BaseModel, Field

from app.advisor.data import AdvisorData
from app.advisor.explain import Explanation
from app.advisor.starter_schemas import AI_WARNING, SOME_PICKS_WILL_LOSE
from app.advisor.starter_service import PickDebate, Progress, debate_note, debate_rounds
from app.advisor.stock import build_stock, row_of
from app.advisor.stock_explain import explain_stock
from app.advisor.stock_schemas import StockPlan, StockRequest
from app.core.config import Settings
from app.llm.base import LLM
from app.portfolio.debates import DebateSource

log = logging.getLogger("uvicorn.error")


class LeftCandidate(BaseModel):
    """A destination of the code answer (offered or waiting for its debate) that is not a destination of the final advice, with the reason."""
    ticker: str
    reason: str


class StockAdvice(BaseModel):
    kind: Literal["stock"] = "stock"
    advice_id: str                                # the job id
    stage: Literal["code", "final"]
    request: StockRequest
    plan: StockPlan
    code_plan_id: str                             # the first plan, from code only, with no debate view
    code_recommended: str | None                  # the option the code answer recommended (before any debate)
    recommendation_changed: bool = False          # the final recommendation differs from the code answer's
    debates: list[PickDebate] = Field(default_factory=list)
    left_candidates: list[LeftCandidate] = Field(default_factory=list)
    new_debates: int = 0
    stored_debates: int = 0
    max_new_debates: int
    debate_level: str
    debate_horizon_days: int
    debate_note: str
    model_note: str | None = None
    explanation: str | None = None
    explanation_source: Literal["model", "template"] | None = None
    explanation_detail: Explanation | None = None
    timings_s: dict[str, float] = Field(default_factory=dict)
    some_picks_will_lose: str = SOME_PICKS_WILL_LOSE
    ai_warning: str = AI_WARNING


def destinations(plan: StockPlan) -> list[str]:
    return [c.ticker for c in plan.candidates if c.status in ("offered", "not_debated_yet")]


def left_candidates(code: StockPlan, final: StockPlan) -> list[LeftCandidate]:
    """Every destination of the code answer that is not one of the final advice, with the reason read from the final plan (do no harm: a rejected
    debate, or the candidate list changed)."""
    now = set(destinations(final))
    by = {c.ticker: c for c in final.candidates}
    out = []
    for t in destinations(code):
        if t in now:
            continue
        c = by.get(t)
        why = (f"{c.status.replace('_', ' ')}: {c.reason}" if c is not None else
               "not among the candidates of the final advice (the screens, the correlation check or the top list changed)")
        out.append(LeftCandidate(ticker=t, reason=why))
    return out


def code_stock_advice(advice_id: str, req: StockRequest, plan: StockPlan, s: Settings, timings: dict[str, float]) -> StockAdvice:
    level, horizon = s.advisor_stock_debate_level, s.advisor_stock_debate_horizon_days
    rec = next((o.kind for o in plan.options if o.recommended), None)
    return StockAdvice(advice_id=advice_id, stage="code", request=req, plan=plan, code_plan_id=plan.plan_id, code_recommended=rec,
                       max_new_debates=s.advisor_stock_max_new_debates, debate_level=level, debate_horizon_days=horizon,
                       debate_note=debate_note(horizon, level), timings_s={k: round(v, 3) for k, v in timings.items()})


def run_stock_debates_and_explain(advice: StockAdvice, data: AdvisorData, source: DebateSource, explain_llm: LLM | None, s: Settings,
                                  progress: Progress | None = None, no_model_reason: str = "", explain_off_reason: str = "") -> StockAdvice:
    """The job's work after the code answer: debates (the stock first, stored runs first, at most the cap of new ones), the options again with
    the views (and the counterfactual), the explanation."""
    req = advice.request
    t0 = time.perf_counter()
    build_t: dict = {}
    plan, views, records, started = debate_rounds(req.as_of, list(advice.plan.to_debate),
                                                  lambda v: build_stock(req, data, v, s, timings=build_t), source,
                                                  s.advisor_stock_debate_level, s.advisor_stock_debate_horizon_days,
                                                  s.advisor_stock_max_new_debates, s.advisor_stock_composite_min,
                                                  "ADVISOR_STOCK_MAX_NEW_DEBATES", progress)
    if plan is None:                                  # nothing to debate (no debatable stock involved): the code answer is the final plan
        plan = advice.plan
    t1 = time.perf_counter()
    if progress:
        progress("explanation", "writing the explanation (one short model call, checked by code)", 0, 0)
    ex = explain_stock(plan, explain_llm, s.advisor_explain_max_words, explain_off_reason)
    t2 = time.perf_counter()
    used = {req.ticker} | {c.ticker for c in plan.candidates if c.status == "offered"}
    for t, r in records.items():
        r.in_plan = t in used
        if t == req.ticker and r.source != "none":
            row, why = row_of(views.get(t), s)
            r.passed, r.problem = None, None          # the destination rule does not apply to the stock asked about: its row does
            r.reason = f"{r.reason}; row {row}: {why}"
    note = None
    if source.stopped:
        note = f"model calls were stopped during the debates: {source.stopped}"
    elif source.llm is None or source.stored_only:
        note = f"no new debate could be run: {no_model_reason or 'no model is configured'}; stored runs were used where they exist"
    rec = next((o.kind for o in plan.options if o.recommended), None)
    stored = sum(1 for r in records.values() if r.source == "stored")
    debates_s = t1 - t0
    timings = {**advice.timings_s, "debates_and_rebuild": round(debates_s, 3),
               **{f"final_{k}": v for k, v in build_t.items()}, "explanation": round(t2 - t1, 3)}
    log.info("advisor stock %s %s as of %s: seconds per stage %s; new debates %s, stored %s", advice.advice_id, req.ticker, req.as_of, timings,
             started, stored)
    return advice.model_copy(update={
        "stage": "final", "plan": plan, "debates": sorted(records.values(), key=lambda r: (r.ticker != req.ticker, not r.in_plan, r.ticker)),
        "left_candidates": left_candidates(advice.plan, plan), "recommendation_changed": rec != advice.code_recommended,
        "new_debates": started, "stored_debates": stored, "model_note": note, "explanation": ex.text, "explanation_source": ex.source,
        "explanation_detail": ex, "timings_s": timings})
