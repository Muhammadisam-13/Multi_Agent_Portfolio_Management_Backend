"""Q3, the portfolio advisor, as a service (advisor build plan B5b, docs/advisor/advisor-portfolio.md, D52): the review from code, the holdings'
stored debates, the debates of the trades that need one (largest first, at most K new ones), the review again with the views (and the advice
counterfactual) and the checked explanation. The route (`app/api/advisor.py`) runs `run_portfolio_debates_and_explain` in a background job; this
module holds no web code.

Debates:
  * HOLDINGS: a STORED run only, with /suggest's reuse rule (`DebateSource.stored`), at ADVISOR_PORTFOLIO_DEBATE_LEVEL and _HORIZON_DAYS. No new
    debate is started to review a holding (D52): the number of model calls must not grow with the number of holdings, and a sale on a debate
    needs a confident faithful 'down' that a stored run gives or no run gives. A holding without a stored run keeps the 'weak' row (no debate
    sale). A holding that a candidate would BUY MORE of (an "add" destination, used when the level has no room for a new stock) is a buy like
    any other: it is debated as a trade, under K.
  * TRADES that need a debate (every buy; `plan.to_debate`, largest first): `debate_rounds`, shared with the starter and the stock advice: a stored
    run first, then a new debate while fewer than K were started (K = ADVISOR_PORTFOLIO_K_INTERACTIVE, or _K_DEEP for a deep review), then the
    review again with the views; a destination whose debate fails is not bought and the next one is named, debated in the next round under the same
    cap. Trades still waiting stay "not yet fully checked" and out of the portfolio shown.
  * "Check these too" (`run_portfolio_check`): the same rounds on the finished advice with K_DEEP, on request.
The risk level and goal never start a debate: a debate depends only on the stock, the date, the horizon and the level.
Seconds per stage are recorded in `timings_s` and logged.
"""

from __future__ import annotations

import logging
import time
from typing import Literal

from pydantic import BaseModel, Field

from app.advisor.data import AdvisorData
from app.advisor.explain import Explanation
from app.advisor.portfolio import build_portfolio
from app.advisor.portfolio_explain import explain_portfolio
from app.advisor.portfolio_schemas import PortfolioPlan, PortfolioRequest
from app.advisor.starter_schemas import AI_WARNING, SOME_PICKS_WILL_LOSE, DebateView
from app.advisor.starter_service import PickDebate, Progress, _record, debate_note, debate_rounds, view_from
from app.core.config import Settings
from app.llm.base import LLM
from app.portfolio.debates import DebateSource

log = logging.getLogger("uvicorn.error")


class LeftTrade(BaseModel):
    """A trade still waiting in the code answer that is not waiting and not bought in the final advice, with the reason."""
    ticker: str
    reason: str


class PortfolioAdvice(BaseModel):
    kind: Literal["portfolio"] = "portfolio"
    advice_id: str                                # the job id
    stage: Literal["code", "final"]
    request: PortfolioRequest
    plan: PortfolioPlan
    code_plan_id: str                             # the first review, from code only, with no debate view
    code_recommended: str | None                  # the candidate the code answer recommended
    recommendation_changed: bool = False
    holding_debates: list[PickDebate] = Field(default_factory=list)    # stored runs of the holdings (never new ones)
    debates: list[PickDebate] = Field(default_factory=list)            # the trades' debates (stored or new)
    left_trades: list[LeftTrade] = Field(default_factory=list)
    not_yet_checked: list[str] = Field(default_factory=list)          # trades still waiting for a debate: "check these too" debates them
    k: int                                        # the cap of new debates of this run
    k_name: str
    new_debates: int = 0
    stored_debates: int = 0
    checks: int = 0                               # "check these too" runs done on this advice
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


def k_for(review: str, s: Settings) -> tuple[int, str]:
    if review == "deep":
        return s.advisor_portfolio_k_deep, "ADVISOR_PORTFOLIO_K_DEEP"
    return s.advisor_portfolio_k_interactive, "ADVISOR_PORTFOLIO_K_INTERACTIVE"


def code_portfolio_advice(advice_id: str, req: PortfolioRequest, plan: PortfolioPlan, s: Settings, timings: dict[str, float]) -> PortfolioAdvice:
    k, name = k_for(req.review, s)
    level, horizon = s.advisor_portfolio_debate_level, s.advisor_portfolio_debate_horizon_days
    return PortfolioAdvice(advice_id=advice_id, stage="code", request=req, plan=plan, code_plan_id=plan.plan_id, code_recommended=plan.recommended,
                           not_yet_checked=list(plan.to_debate), k=k, k_name=name, debate_level=level, debate_horizon_days=horizon,
                           debate_note=debate_note(horizon, level), timings_s={k_: round(v, 3) for k_, v in timings.items()})


def holding_views(req: PortfolioRequest, data: AdvisorData, source: DebateSource, s: Settings,
                  progress: Progress | None = None) -> tuple[dict[str, DebateView], dict[str, PickDebate]]:
    """The holdings' STORED runs (reuse rule), never a new debate."""
    level, horizon = s.advisor_portfolio_debate_level, s.advisor_portfolio_debate_horizon_days
    views: dict[str, DebateView] = {}
    records: dict[str, PickDebate] = {}
    held = [h.ticker for h in req.holdings if h.lots > 0]
    for i, t in enumerate(held, start=1):
        if progress and (i == 1 or i % 10 == 0 or i == len(held)):
            progress("holdings", f"stored debates of the holdings ({i} of {len(held)}); no new debate is run for a holding", i, len(held))
        if not data.can_debate(t):
            continue
        lk = source.stored(t, req.as_of, horizon, level)
        if lk is not None and lk.run is not None:
            views[t] = view_from(lk.run)
            records[t] = _record(t, lk, lk.reason, level, horizon, s.advisor_portfolio_composite_min)
        else:
            why = source.not_reused.get((t, req.as_of, horizon, level))
            records[t] = _record(t, None, f"no stored debate for {t} as of {req.as_of} at {horizon} days and level {level}; a holding is not "
                                          f"debated anew for its review, only as a buy (D52)" + (f"; {why}" if why else ""), level, horizon, s.advisor_portfolio_composite_min)
    for r in records.values():
        r.in_plan = True
        r.passed, r.problem = None, None                  # the destination rule does not apply to a holding: its row does
    return views, records


def left_trades(code: PortfolioPlan, final: PortfolioPlan) -> list[LeftTrade]:
    waiting = set(final.to_debate)
    bought = {x.ticker for c in final.candidates for x in c.trades if x.side == "buy"}
    dests = {d.ticker: d for c in final.candidates for d in c.destinations}
    out = []
    for t in code.to_debate:
        if t in waiting or t in bought:
            continue
        d = dests.get(t)
        why = (f"{d.status.replace('_', ' ')}: {d.reason}" if d is not None else
               "not among the destinations of the final review (the screens, the correlation check or the list of candidates changed)")
        out.append(LeftTrade(ticker=t, reason=why))
    return out


def _debate_and_rebuild(advice: PortfolioAdvice, data: AdvisorData, source: DebateSource, explain_llm: LLM | None, s: Settings, k: int,
                        k_name: str, hold_views: dict[str, DebateView], hold_records: dict[str, PickDebate], prior: dict[str, DebateView],
                        prior_records: dict[str, PickDebate], progress: Progress | None, no_model_reason: str, explain_off_reason: str,
                        timings: dict[str, float]) -> PortfolioAdvice:
    req = advice.request
    level, horizon = s.advisor_portfolio_debate_level, s.advisor_portfolio_debate_horizon_days
    build_t: dict = {}
    t0 = time.perf_counter()
    todo = [t for t in advice.plan.to_debate if t not in prior_records or prior_records[t].source == "none"]
    plan, views, records, started = debate_rounds(req.as_of, todo,
                                                  lambda v: build_portfolio(req, data, {**hold_views, **prior, **v}, s, timings=build_t), source,
                                                  level, horizon, k, s.advisor_portfolio_composite_min, k_name, progress)
    if plan is None:                                   # nothing to debate: the review with the holdings' views is final
        plan = build_portfolio(req, data, {**hold_views, **prior}, s, timings=build_t)
    t1 = time.perf_counter()
    if progress:
        progress("explanation", "writing the explanation (one short model call, checked by code)", 0, 0)
    ex = explain_portfolio(plan, explain_llm, s.advisor_explain_max_words, explain_off_reason)
    t2 = time.perf_counter()
    all_records = {**{t: r for t, r in prior_records.items() if r.source != "none"}, **records}
    bought = {x.ticker for c in plan.candidates for x in c.trades if x.side == "buy"}
    for t, r in all_records.items():
        r.in_plan = t in bought
    note = None
    if source.stopped:
        note = f"model calls were stopped during the debates: {source.stopped}"
    elif source.llm is None or source.stored_only:
        note = f"no new debate could be run: {no_model_reason or 'no model is configured'}; stored runs were used where they exist"
    stored = sum(1 for r in all_records.values() if r.source == "stored") + sum(1 for r in hold_records.values() if r.source == "stored")
    timings = {**timings, "debates_and_rebuild": round(t1 - t0, 3), **{f"final_{k_}": v for k_, v in build_t.items()},
               "explanation": round(t2 - t1, 3)}
    log.info("advisor portfolio %s: %s holdings as of %s, %s review: seconds per stage %s; new debates %s (cap %s), stored %s",
             advice.advice_id, len(req.holdings), req.as_of, req.review, timings, started, k, stored)
    return advice.model_copy(update={
        "stage": "final", "plan": plan, "holding_debates": sorted(hold_records.values(), key=lambda r: r.ticker),
        "debates": sorted(all_records.values(), key=lambda r: (not r.in_plan, r.ticker)), "left_trades": left_trades(advice.plan, plan),
        "not_yet_checked": list(plan.to_debate), "recommendation_changed": plan.recommended != advice.code_recommended, "k": k, "k_name": k_name,
        "new_debates": started, "stored_debates": stored, "model_note": note, "explanation": ex.text,
        "explanation_source": ex.source, "explanation_detail": ex, "timings_s": timings})


def run_portfolio_debates_and_explain(advice: PortfolioAdvice, data: AdvisorData, source: DebateSource, explain_llm: LLM | None, s: Settings,
                                      progress: Progress | None = None, no_model_reason: str = "", explain_off_reason: str = "") -> PortfolioAdvice:
    """The job's work after the code answer: the holdings' stored runs, the review with them, the trades' debates (at most K new, largest first),
    the review again with every view (and the counterfactual), the explanation."""
    req = advice.request
    t0 = time.perf_counter()
    hv, hr = holding_views(req, data, source, s, progress)
    t1 = time.perf_counter()
    first = build_portfolio(req, data, hv, s, counterfactual=False) if hv else advice.plan
    t2 = time.perf_counter()
    start = advice.model_copy(update={"plan": first})
    timings = {**advice.timings_s, "holding_debates": round(t1 - t0, 3), "review_with_holding_debates": round(t2 - t1, 3)}
    return _debate_and_rebuild(start, data, source, explain_llm, s, advice.k, advice.k_name, hv, hr, {}, {}, progress, no_model_reason,
                               explain_off_reason, timings)


def run_portfolio_check(advice: PortfolioAdvice, data: AdvisorData, source: DebateSource, explain_llm: LLM | None, s: Settings,
                        progress: Progress | None = None, no_model_reason: str = "", explain_off_reason: str = "") -> PortfolioAdvice:
    """"Check these too": debate the trades the finished advice left not yet fully checked, with the deep cap (ADVISOR_PORTFOLIO_K_DEEP), stored
    runs first, and build the review again. The holdings' views and the trades already debated are kept (looked up again from the store: the
    reuse rule returns the same runs)."""
    req = advice.request
    t0 = time.perf_counter()
    hv, hr = holding_views(req, data, source, s, progress)
    level, horizon = s.advisor_portfolio_debate_level, s.advisor_portfolio_debate_horizon_days
    prior: dict[str, DebateView] = {}
    prior_records: dict[str, PickDebate] = {}
    for r in advice.debates:
        if r.source == "none":
            continue
        lk = source.stored(r.ticker, req.as_of, horizon, level)
        if lk is not None and lk.run is not None:
            prior[r.ticker] = view_from(lk.run)
            prior_records[r.ticker] = _record(r.ticker, lk, lk.reason, level, horizon, s.advisor_portfolio_composite_min)
    timings = {"check_lookup": round(time.perf_counter() - t0, 3)}
    out = _debate_and_rebuild(advice, data, source, explain_llm, s, s.advisor_portfolio_k_deep, "ADVISOR_PORTFOLIO_K_DEEP", hv, hr, prior,
                              prior_records, progress, no_model_reason, explain_off_reason, timings)
    return out.model_copy(update={"checks": advice.checks + 1})
