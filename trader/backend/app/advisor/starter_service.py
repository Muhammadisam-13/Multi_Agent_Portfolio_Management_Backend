"""The starter portfolio as a service (advisor build plan B3b, docs/advisor/advisor-starter-api.md, D49): the code plan, the debates of its
picks, the plan again with the debate views, and the checked explanation. The route (`app/api/advisor.py`) runs `run_debates_and_explain` in a
background job; this module holds no web code.

Debates of the picks (`debate_picks`):
  * a STORED run first, with /suggest's reuse rule (`DebateSource.stored`): status ok, the same ticker, as_of, horizon and level, the current
    templates, made WITHOUT a question, and the same evidence (its bundle_hash equals the hash of the bundle the debate would read now);
  * otherwise a NEW debate through the faithful pipeline (`DebateSource.get`), at most ADVISOR_STARTER_MAX_NEW_DEBATES per plan (stored runs do not
    count), only when a model may be called; a failed model debate that stops model calls (quota, unreachable ...) ends the new debates;
  * `build_starter` is called again with the views; a pick that is down, contested, abstained or below the composite threshold is swapped for the
    next candidate (rule 6, do no harm). A newcomer is debated in the next round, under the same cap; the rounds end when every pick has a debate
    or none can be had. Picks left without a debate stay "not yet debated" and the plan stays preliminary.
Every pick says whether it has a debate and where it came from; every swap keeps its reason.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Callable, Literal

from pydantic import BaseModel, Field

from app.advisor.data import AdvisorData
from app.advisor.explain import Explanation, explain
from app.advisor.starter import build_starter, debate_problem
from app.advisor.starter_schemas import AI_WARNING, SOME_PICKS_WILL_LOSE, DebateView, StarterPlan, StarterRequest, Swap
from app.core.config import Settings
from app.faithfulness.pipeline import effective_direction
from app.llm.base import LLM
from app.portfolio.debates import DebateSource, Lookup, is_contested

Progress = Callable[[str, str, int, int], None]


class PickDebate(BaseModel):
    """What is known about the debate of one stock the plan considered (a pick, or a stock swapped out)."""
    ticker: str
    in_plan: bool                                 # a pick of the final plan
    source: Literal["stored", "new", "none"]
    run_id: str | None = None
    reason: str                                   # where the run came from, or why there is none
    level: str
    horizon_days: int
    direction: str | None = None                  # up / down / hold (the final, faithfulness-checked direction)
    confidence: float | None = None
    contested: bool | None = None
    abstained: bool | None = None
    composite: float | None = None
    passed: bool | None = None                    # rule 6: None when there is no debate
    problem: str | None = None                    # why it failed rule 6
    link: str | None = None                       # API path of the run


class NotDebated(BaseModel):
    ticker: str
    reason: str


class LeftPlan(BaseModel):
    """A pick of the code plan that is not in the final plan and was not swapped out by rule 6: the plan built again with the debate views gave it
    no place (after a swap the weights change, so the minimum-position rule and the number of places can choose other stocks)."""
    ticker: str
    rank: int | None                              # its rank among the debatable candidates of the final plan
    reason: str


class StarterAdvice(BaseModel):
    kind: Literal["starter"] = "starter"          # which advice this is (GET /advise/jobs/{id} serves starter and stock advice)
    advice_id: str                                # the job id
    stage: Literal["code", "final"]               # code: the plan from code only (debates and explanation still running); final: done
    request: StarterRequest
    plan: StarterPlan
    code_plan_id: str                             # the first plan, from code only, with no debate view
    debates: list[PickDebate] = Field(default_factory=list)
    debated_picks: list[str] = Field(default_factory=list)
    not_debated_picks: list[NotDebated] = Field(default_factory=list)
    swaps: list[Swap] = Field(default_factory=list)       # every rule-6 swap of the final plan, with its reason
    left_plan: list[LeftPlan] = Field(default_factory=list)   # picks of the code plan that left the final plan for another reason
    new_debates: int = 0
    stored_debates: int = 0
    max_new_debates: int
    debate_level: str
    debate_horizon_days: int
    debate_note: str
    model_note: str | None = None                 # why no new debate could be run, when that is the case
    explanation: str | None = None
    explanation_source: Literal["model", "template"] | None = None
    explanation_detail: Explanation | None = None
    timings_s: dict[str, float] = Field(default_factory=dict)
    some_picks_will_lose: str = SOME_PICKS_WILL_LOSE
    ai_warning: str = AI_WARNING


def debate_note(horizon: int, level: str) -> str:
    return (f"Each debate (bull, bear and judge, checked for faithfulness at level {level}) looks {horizon} trading days ahead from the plan's "
            f"as_of. Your horizon is longer, so a debate is a check of the evidence now, not a forecast for the whole horizon.")


def view_from(run) -> DebateView:
    """The rule-6 view of a stored or new run: the final (faithfulness-checked) direction, contested, abstained, the composite."""
    final = run.final_prediction or run.prediction
    rep = run.faithfulness
    return DebateView(direction=effective_direction(final), confidence=max(0.0, min(1.0, float(final.confidence))) if final else None,
                      contested=is_contested(run), abstained=bool(final.abstained) if final else False,
                      composite=rep.composite if rep is not None else None, run_id=run.run_id, as_of=run.as_of)


def _record(t: str, lk: Lookup | None, reason: str, level: str, horizon: int, threshold: float) -> PickDebate:
    if lk is None or lk.run is None:
        return PickDebate(ticker=t, in_plan=False, source="none", reason=reason, level=level, horizon_days=horizon)
    v = view_from(lk.run)
    why = debate_problem(v, threshold)
    return PickDebate(ticker=t, in_plan=False, source=lk.source, run_id=v.run_id, reason=lk.reason, level=level, horizon_days=horizon,
                      direction=v.direction, confidence=v.confidence, contested=v.contested, abstained=v.abstained, composite=v.composite,
                      passed=why is None, problem=why, link=f"/debate/{v.run_id}")


def debate_rounds(as_of: date, to_debate: list[str], rebuild: Callable[[dict[str, DebateView]], object], source: DebateSource, level: str,
                  horizon: int, cap: int, threshold: float, cap_name: str, progress: Progress | None = None
                  ) -> tuple[object, dict[str, DebateView], dict[str, PickDebate], int]:
    """The rounds shared by the starter (B3b) and the stock advice (B4b): debate every ticker of `to_debate` not yet looked at (a stored run with
    /suggest's reuse rule first, then a new debate while fewer than `cap` were started and a model may be called), then `rebuild(views)`; repeat
    with the rebuilt plan's `to_debate` until nothing is left to look at. Returns the last plan, the views, a record per ticker, the new debates."""
    views: dict[str, DebateView] = {}
    records: dict[str, PickDebate] = {}
    started = 0
    model_ok = source.llm is not None and not source.stored_only
    rounds = 0
    plan = None
    while True:
        todo = [t for t in to_debate if t not in records]
        if not todo:
            break
        rounds += 1
        for i, t in enumerate(todo, start=1):
            if progress:
                progress("debates", f"round {rounds}: debate of {t} ({i} of {len(todo)}); new debates so far {started} of at most {cap}", i, len(todo))
            lk = source.stored(t, as_of, horizon, level)
            reason = ""
            if lk is None:
                skipped = source.not_reused.get((t, as_of, horizon, level))
                if model_ok and started < cap and not source.stopped:
                    before = source.model_runs
                    lk = source.get(t, as_of, horizon, level)
                    started += source.model_runs - before
                    reason = lk.reason
                elif model_ok and not source.stopped:
                    reason = (f"no stored debate for {t} as of {as_of} at {horizon} days and level {level}; not debated now: the plan's cap of "
                              f"{cap} new debate(s) was reached ({cap_name})" + (f"; {skipped}" if skipped else ""))
                else:
                    reason = source.get(t, as_of, horizon, level).reason      # no model call is possible here: it gives the reason
            rec = _record(t, lk if lk is not None and lk.run is not None else None, reason or (lk.reason if lk else ""), level, horizon, threshold)
            records[t] = rec
            if lk is not None and lk.run is not None:
                views[t] = view_from(lk.run)
        if progress:
            progress("rebuild", f"round {rounds}: the plan again with {len(views)} debate view(s)", 0, 0)
        plan = rebuild(views)
        to_debate = list(plan.to_debate)
    return plan, views, records, started


def debate_picks(req: StarterRequest, data: AdvisorData, plan: StarterPlan, source: DebateSource, s: Settings,
                 progress: Progress | None = None) -> tuple[StarterPlan, dict[str, DebateView], dict[str, PickDebate], int]:
    """Rounds of: debate the plan's `to_debate` (stored first, then new up to the cap), rebuild with every view known. Returns the final plan, the
    views, a record per stock looked at, and the number of new debates started."""
    out, views, records, started = debate_rounds(req.as_of, list(plan.to_debate), lambda v: build_starter(req, data, v), source,
                                                 s.advisor_starter_debate_level, s.advisor_starter_debate_horizon_days,
                                                 s.advisor_starter_max_new_debates, s.advisor_starter_composite_min,
                                                 "ADVISOR_STARTER_MAX_NEW_DEBATES", progress)
    plan = out if out is not None else plan
    picks = {p.ticker for p in plan.picks}
    for t, r in records.items():
        r.in_plan = t in picks
    return plan, views, records, started


def left_plan(code: StarterPlan, final: StarterPlan) -> list[LeftPlan]:
    """Every pick of the code plan that is not in the final plan and is not one of its rule-6 swaps, with the reason read from the final plan."""
    finals = [p.ticker for p in final.picks]
    swapped = {s.ticker for s in final.swaps}
    ranked = next((e.tickers for e in final.trace if e.rule == "R1_DEBATABLE"), [])
    swap_txt = ", ".join(s.ticker for s in final.swaps)
    out = []
    for p in code.picks:
        t = p.ticker
        if t in finals or t in swapped:
            continue
        rank = ranked.index(t) + 1 if t in ranked else None
        skip = next((s for s in final.skips if s.ticker == t), None)
        excl = next((e for e in final.exclusions if e.ticker == t), None)
        if skip is not None:
            why = f"in the plan built again with the debate views, rule {skip.rule}: {skip.reason}"
        elif excl is not None:
            why = f"in the plan built again with the debate views rule {excl.rule} excluded it: {excl.reason}"
        else:
            above = [x for x in finals if x not in {q.ticker for q in code.picks} and t in ranked and x in ranked and ranked.index(x) < ranked.index(t)]
            why = (f"ranked {rank} of {len(ranked)} candidates; in the plan built again with the debate views"
                   + (f" (after {swap_txt} was swapped out by rule 6)" if swap_txt else "")
                   + (f", the weights changed and {', '.join(above)}, ranked higher, now passed the minimum position, so the "
                      f"{final.n_positions_target} places were filled before it" if above else
                      f", the {final.n_positions_target} places were filled by other picks"))
        out.append(LeftPlan(ticker=t, rank=rank, reason=why))
    return out


def summary_lists(plan: StarterPlan, records: dict[str, PickDebate]) -> tuple[list[str], list[NotDebated]]:
    debated = [p.ticker for p in plan.picks if p.status == "debated"]
    waiting = [NotDebated(ticker=p.ticker, reason=records[p.ticker].reason if p.ticker in records else "not looked up")
               for p in plan.picks if p.status != "debated"]
    return debated, waiting


def code_advice(advice_id: str, req: StarterRequest, plan: StarterPlan, s: Settings, seconds: float) -> StarterAdvice:
    """The first answer, from code only: the plan without debate views; debates and the explanation are still to come."""
    level, horizon = s.advisor_starter_debate_level, s.advisor_starter_debate_horizon_days
    return StarterAdvice(advice_id=advice_id, stage="code", request=req, plan=plan, code_plan_id=plan.plan_id,
                         not_debated_picks=[NotDebated(ticker=t, reason="the debates are running") for t in plan.to_debate],
                         swaps=list(plan.swaps), max_new_debates=s.advisor_starter_max_new_debates, debate_level=level,
                         debate_horizon_days=horizon, debate_note=debate_note(horizon, level), timings_s={"code": round(seconds, 3)})


def run_debates_and_explain(advice: StarterAdvice, data: AdvisorData, source: DebateSource, explain_llm: LLM | None, s: Settings,
                            progress: Progress | None = None, no_model_reason: str = "", explain_off_reason: str = "") -> StarterAdvice:
    """The job's work after the code answer: debates (stored first, at most the cap of new ones), the plan with the views, the explanation."""
    t0 = time.perf_counter()
    plan, _, records, started = debate_picks(advice.request, data, advice.plan, source, s, progress)
    t1 = time.perf_counter()
    if progress:
        progress("explanation", "writing the explanation (one short model call, checked by code)", 0, 0)
    ex = explain(plan, explain_llm, s.advisor_explain_max_words, explain_off_reason)
    t2 = time.perf_counter()
    debated, waiting = summary_lists(plan, records)
    note = None
    if source.stopped:
        note = f"model calls were stopped during the debates: {source.stopped}"
    elif source.llm is None or source.stored_only:
        note = f"no new debate could be run: {no_model_reason or 'no model is configured'}; stored runs were used where they exist"
    stored = sum(1 for r in records.values() if r.source == "stored")
    return advice.model_copy(update={
        "stage": "final", "plan": plan, "debates": sorted(records.values(), key=lambda r: (not r.in_plan, r.ticker)),
        "debated_picks": debated, "not_debated_picks": waiting, "swaps": list(plan.swaps), "left_plan": left_plan(advice.plan, plan),
        "new_debates": started, "stored_debates": stored,
        "model_note": note, "explanation": ex.text, "explanation_source": ex.source, "explanation_detail": ex,
        "timings_s": {**advice.timings_s, "debates": round(t1 - t0, 3), "explanation": round(t2 - t1, 3)}})


def resolve_as_of(data: AdvisorData, as_of: date | None) -> date:
    latest = data.market.latest_date()
    if as_of is None:
        if latest is None:
            raise ValueError(f"{data.market.name} has no prices")
        return latest
    return as_of
