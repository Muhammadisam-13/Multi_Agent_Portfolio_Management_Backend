"""Advisor routes (advisor build plan B3b, D49; docs/advisor/advisor-starter-api.md).

    POST /advise/starter        the starter plan from code at once (seconds), plus a job id; the job then debates the picks (stored runs first, at
                                most ADVISOR_STARTER_MAX_NEW_DEBATES new ones), builds the plan again with the debate views and writes the
                                checked explanation
    POST /advise/stock          Q2 as an advisor (B4b, D50): the options for one stock from code at once, plus a job id; the job debates the stock
                                and its candidates at ADVISOR_STOCK_DEBATE_LEVEL (stored runs first, at most ADVISOR_STOCK_MAX_NEW_DEBATES new
                                ones), builds the options again with the views (and the advice counterfactual) and writes the checked explanation
    POST /advise/portfolio      Q3, the portfolio advisor (B5b, D52): with an intake field missing, the questions to ask (no job, no model call);
                                otherwise the T0 review and three candidate portfolios from code at once, plus a job id; the job reads the
                                holdings' stored debates, debates the trades that need one (largest first, stored runs first, at most K new:
                                ADVISOR_PORTFOLIO_K_INTERACTIVE, or _K_DEEP for review "deep"), builds the review again and writes the explanation
    POST /advise/portfolio/{job_id}/check   "check these too": a new job that debates the trades a finished review left not yet fully checked
                                (at most ADVISOR_PORTFOLIO_K_DEEP new debates) and builds the review again
    GET  /advise/jobs/{job_id}  the job's status and stage, and the advice (the code answer while it runs, the final answer when done)
    GET  /advise/status         the background warm-up of the newest as_of (started with the API)

Errors: 422 bad input (unknown risk level, goal, horizon or experience; amount <= 0; as_of after the data or not a trading day); 404 unknown job;
503 prices or evidence not usable. Every reply carries the AI warning; the plan carries "some picks will lose". No request fetches anything from
outside: prices and evidence are the snapshot / database the rest of the API reads. Jobs and their advice live in memory (a restart forgets them;
new debate runs are stored like any other run).

Where the advisor's prices come from (`advisor_data_for`): with the database settings, `evidence.prices` (the same MarketData as /suggest) and the
Mizan store; with EVIDENCE_SOURCE=mizan and files, the price items of the same Mizan snapshot the debates read; otherwise our own snapshot.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from datetime import date
from types import SimpleNamespace
from typing import Annotated, Literal, Union

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.advisor.data import AdvisorData
from app.advisor.starter import build_starter
from app.advisor.starter_schemas import Experience, Horizon, StarterInputError, StarterRequest
from app.advisor.starter_service import StarterAdvice, code_advice, run_debates_and_explain
from app.advisor.portfolio import build_portfolio, intake_questions, missing_intake
from app.advisor.portfolio_schemas import IntakeQuestion, PortfolioInputError, PortfolioRequest, Review
from app.advisor.portfolio_service import PortfolioAdvice, code_portfolio_advice, run_portfolio_check, run_portfolio_debates_and_explain
from app.advisor.stock import build_stock
from app.advisor.stock_schemas import HoldingIn, StockInputError, StockRequest
from app.advisor.stock_service import StockAdvice, code_stock_advice, run_stock_debates_and_explain
from app.agents.storage import DebateRepository
from app.api.debate import get_repository
from app.api.evidence import AI_WARNING
from app.api.portfolio import get_evidence_key, get_store_factory, get_suggest_llm, model_off_reason, suggest_llm_for
from app.core.config import Settings, get_settings
from app.llm import get_llm
from app.llm.backends import settings_for_backend
from app.llm.base import LLM, LLMUnavailable
from app.portfolio.debates import DebateSource
from app.portfolio.jobs import Job, JobFailed, JobManager, Reporter
from app.portfolio.market import MarketData
from app.schemas import MACRO

router = APIRouter(tags=["advisor"])
log = logging.getLogger("uvicorn.error")


# --- data ------------------------------------------------------------------------------------------------------------------------------------
def market_from_store(store, settings: Settings) -> MarketData:
    """Daily prices from a store's own price items (EVIDENCE_SOURCE=mizan with files): the same snapshot the debates read."""
    from app.bridge.mizan import price_frame

    by: dict[str, list] = {}
    for i in store.index:
        if i.kind == "price" and i.ticker != MACRO:
            by.setdefault(i.ticker, []).append(i)
    frames = {t: f for t, items in by.items() if (f := price_frame(items)) is not None}
    return MarketData(frames, f"{store.snapshot_name} price items", settings, store.index.ids())


def advisor_data_for(app: FastAPI, settings: Settings) -> AdvisorData:
    """The AdvisorData of the configured data, kept in app.state while its prices and evidence are the same objects (so its per-as_of scorebook and
    view, and the warm-up's work, are reused). Raises HTTPException 503 when the data cannot be read."""
    from app.api.evidence import _mizan_store, get_evidence_store
    from app.api.portfolio import _db_market, get_market
    from app.portfolio.prices_db import prices_from_database

    shim = SimpleNamespace(app=app)
    state = app.state.__dict__
    if prices_from_database(settings):
        store = _mizan_store(app, settings)
        market = _db_market(shim, settings)
    elif settings.evidence_source == "mizan":
        store = _mizan_store(app, settings)
        mc = state.setdefault("advisor_store_market", {})
        if mc.get("store") is not store:
            mc.update(store=store, market=market_from_store(store, settings))
        market = mc["market"]
    else:
        store = get_evidence_store(shim, settings)
        market = get_market(shim, settings)
    cache = state.setdefault("advisor_data", {})
    key = (id(market), id(store))
    with state.setdefault("advisor_data_lock", threading.Lock()):
        if cache.get("key") != key:
            cache.clear()
            cache.update(key=key, data=AdvisorData.from_store(market, store, settings))
        return cache["data"]


def get_advisor_data(request: Request, settings: Settings = Depends(get_settings)) -> AdvisorData:
    """Tests override this."""
    return advisor_data_for(request.app, settings)


# --- warm-up ---------------------------------------------------------------------------------------------------------------------------------
class WarmState(BaseModel):
    status: Literal["off", "running", "done", "failed"] = "off"
    as_of: date | None = None
    stocks: int | None = None
    seconds: float | None = None
    price_source: str | None = None
    error: str | None = None


def warm_advisor(app: FastAPI, settings: Settings) -> WarmState:
    """D49: compute the newest as_of's scorebook and the indicators of every scored stock, so the first starter request does not. Never raises: a
    failure is recorded (and logged) and the API runs on; the first request then does the work itself."""
    state = app.state.__dict__
    ev: threading.Event = state.setdefault("advisor_warm_event", threading.Event())
    state["advisor_warm"] = WarmState(status="running")
    try:
        data = advisor_data_for(app, settings)
        latest = data.market.latest_date()
        if latest is None:
            raise ValueError(f"{data.market.name} has no prices")
        done = data.warm(latest)
        ws = WarmState(status="done", as_of=latest, stocks=done["stocks"], seconds=done["seconds"], price_source=done["price_source"])
        log.warning("advisor warmed: as_of %s, %s stocks, %.2f s", latest, done["stocks"], done["seconds"])
    except Exception as exc:                       # noqa: BLE001 - startup must not fail because the data is not reachable
        detail = getattr(exc, "detail", None) or f"{type(exc).__name__}: {exc}"
        ws = WarmState(status="failed", error=str(detail)[:300])
        log.warning("advisor not warmed, continuing: %s", ws.error)
    state["advisor_warm"] = ws
    ev.set()
    return ws


def start_warm(app: FastAPI, settings: Settings) -> threading.Thread | None:
    """Starts `warm_advisor` in a background thread (ADVISOR_WARM_ON_START). The API answers while it runs."""
    if not settings.advisor_warm_on_start:
        return None
    app.state.__dict__["advisor_warm_event"] = threading.Event()
    app.state.__dict__["advisor_warm"] = WarmState(status="running")
    th = threading.Thread(target=warm_advisor, args=(app, settings), name="advisor-warm", daemon=True)
    th.start()
    return th


def wait_for_warm(app: FastAPI, timeout: float) -> None:
    ev = app.state.__dict__.get("advisor_warm_event")
    if ev is not None and not ev.is_set():
        ev.wait(timeout)


@router.get("/advise/status")
def advise_status(request: Request) -> dict:
    return {"warm_up": request.app.state.__dict__.get("advisor_warm", WarmState()), "warning": AI_WARNING}


# --- models ----------------------------------------------------------------------------------------------------------------------------------
def explain_off_reason(settings: Settings, backend: str | None = None) -> str:
    s = settings_for_backend(settings, backend)
    if s.llm_provider == "fake":
        return "no model backend is set up (LLM_PROVIDER is 'fake')"
    try:
        get_llm(s)
    except LLMUnavailable as exc:
        return f"the model cannot be used: {exc}"
    return ""


def get_explain_llm(settings: Settings = Depends(get_settings)):
    """A function backend -> (LLM or None, reason) for the explanation. Tests override this."""
    def build(backend: str | None) -> tuple[LLM | None, str]:
        why = explain_off_reason(settings, backend)
        return (None, why) if why else (get_llm(settings_for_backend(settings, backend)), "")
    return build


def get_advice_jobs(request: Request) -> JobManager:
    """The advisor's own worker (one job at a time), apart from /suggest's, so a starter plan never waits behind a long suggestion."""
    return request.app.state.__dict__.setdefault("advice_jobs", JobManager())


def advice_store(app: FastAPI) -> dict[str, "StarterAdvice | StockAdvice | PortfolioAdvice"]:
    return app.state.__dict__.setdefault("advice_results", {})


# --- routes ----------------------------------------------------------------------------------------------------------------------------------
class StarterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_pkr: float = Field(gt=0, description="cash to invest, PKR")
    risk_level: str = Field(description="Conservative / Balanced / Growth (app) or conservative / moderate / aggressive")
    goal: str = Field(description="preserve / income / growth / stability / balanced")
    horizon: Horizon
    experience: Experience
    as_of: date | None = Field(None, description="a trading day in the data; default: the newest")
    monthly_topup: float | None = Field(None, ge=0)
    avoid: list[str] = Field(default_factory=list, max_length=100)
    backend: Literal["local", "claude", "codex"] | None = Field(None, description="model backend for new debates and the explanation")


AnyAdvice = Annotated[Union[StarterAdvice, StockAdvice, PortfolioAdvice], Field(discriminator="kind")]


class AdviceOut(BaseModel):
    job: Job
    advice: AnyAdvice | None
    reused: Literal["running"] | None = None
    warning: str = AI_WARNING


def starter_job(advice: StarterAdvice, data: AdvisorData, source: DebateSource, explain_llm, settings: Settings, app: FastAPI,
                no_model_reason: str, explain_reason: str):
    def run(report: Reporter) -> str:
        store = advice_store(app)
        store.setdefault(report.id, advice.model_copy(update={"advice_id": report.id}))
        progress = lambda stage, text, step=0, total=0: report(stage, text, step, total)          # noqa: E731
        final = run_debates_and_explain(store[report.id], data, source, explain_llm, settings, progress, no_model_reason, explain_reason)
        store[report.id] = final
        if source.stopped:
            raise JobFailed(f"the model stopped during the debates: {source.stopped}. The plan was still built from the stored runs and the "
                            f"debates that finished; picks left without a debate are marked not yet debated.", source.stopped_kind or "model_error",
                            report.id, source.resets_at)
        return report.id
    return run


@router.post("/advise/starter", response_model=AdviceOut)
def post_starter(body: StarterIn, request: Request, data: AdvisorData = Depends(get_advisor_data),
                 debate_repo: DebateRepository = Depends(get_repository), llm: LLM | None = Depends(get_suggest_llm),
                 store_factory=Depends(get_store_factory), evidence_key=Depends(get_evidence_key), explain_build=Depends(get_explain_llm),
                 jobs: JobManager = Depends(get_advice_jobs), settings: Settings = Depends(get_settings)) -> AdviceOut:
    if body.backend and get_suggest_llm not in request.app.dependency_overrides:
        llm = suggest_llm_for(settings, body.backend)
    as_of = body.as_of or data.market.latest_date()
    if as_of is None:
        raise HTTPException(status_code=503, detail=f"{data.market.name} has no prices")
    try:
        req = StarterRequest(amount_pkr=body.amount_pkr, risk_level=body.risk_level, goal=body.goal, horizon=body.horizon,
                             experience=body.experience, monthly_topup=body.monthly_topup, avoid=body.avoid, as_of=as_of)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="; ".join(str(e.get("msg", e)) for e in exc.errors())) from None
    wait_for_warm(request.app, settings.advisor_warm_wait_s)
    t0 = time.perf_counter()
    try:
        plan = build_starter(req, data)
    except StarterInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    first = code_advice("pending", req, plan, settings, time.perf_counter() - t0)
    no_model = "" if llm is not None else model_off_reason(settings, body.backend)
    ex_llm, ex_reason = explain_build(body.backend)
    source = DebateSource(debate_repo, settings, llm, store_factory, off_reason=no_model, evidence_key=evidence_key)
    key = hashlib.sha256(json.dumps([req.model_dump(mode="json"), data.market.name, body.backend], sort_keys=True).encode()).hexdigest()
    job, reused = jobs.submit_once(starter_job(first, data, source, ex_llm, settings, request.app, no_model, ex_reason), kind="starter", key=key)
    store = advice_store(request.app)
    advice = store.setdefault(job.job_id, first.model_copy(update={"advice_id": job.job_id}))
    return AdviceOut(job=jobs.get(job.job_id) or job, advice=advice, reused="running" if reused else None)


@router.get("/advise/jobs/{job_id}", response_model=AdviceOut)
def get_advice_job(job_id: str, request: Request, jobs: JobManager = Depends(get_advice_jobs)) -> AdviceOut:
    j = jobs.get(job_id)
    if j is None:
        raise HTTPException(status_code=404, detail=f"no advice job {job_id!r} (jobs are kept in memory until the server restarts)")
    return AdviceOut(job=j, advice=advice_store(request.app).get(job_id))


# --- Q2 analysis as an advisor (B4b, D50) ---------------------------------------------------------------------------------------------------
class StockIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(description="the stock asked about (held or not)")
    as_of: date | None = Field(None, description="a trading day in the data; default: the newest")
    horizon: Horizon
    risk_level: str = Field(description="for this question: Conservative / Balanced / Growth (app) or conservative / moderate / aggressive")
    goal: str = Field(description="for this question: preserve / income / growth / stability / balanced")
    holdings: list[HoldingIn] = Field(default_factory=list, max_length=200, description="ticker, lots, avg_cost_pkr (per share)")
    cash_pkr: float = Field(0.0, ge=0)
    new_cash_pkr: float = Field(0.0, ge=0)
    backend: Literal["local", "claude", "codex"] | None = Field(None, description="model backend for new debates and the explanation")


def stock_job(advice: StockAdvice, data: AdvisorData, source: DebateSource, explain_llm, settings: Settings, app: FastAPI, no_model_reason: str,
              explain_reason: str):
    def run(report: Reporter) -> str:
        store = advice_store(app)
        store.setdefault(report.id, advice.model_copy(update={"advice_id": report.id}))
        progress = lambda stage, text, step=0, total=0: report(stage, text, step, total)          # noqa: E731
        final = run_stock_debates_and_explain(store[report.id], data, source, explain_llm, settings, progress, no_model_reason, explain_reason)
        store[report.id] = final
        if source.stopped:
            raise JobFailed(f"the model stopped during the debates: {source.stopped}. The options were still built from the stored runs and the "
                            f"debates that finished; options that need a missing debate are marked waiting.", source.stopped_kind or "model_error",
                            report.id, source.resets_at)
        return report.id
    return run


@router.post("/advise/stock", response_model=AdviceOut)
def post_stock(body: StockIn, request: Request, data: AdvisorData = Depends(get_advisor_data),
               debate_repo: DebateRepository = Depends(get_repository), llm: LLM | None = Depends(get_suggest_llm),
               store_factory=Depends(get_store_factory), evidence_key=Depends(get_evidence_key), explain_build=Depends(get_explain_llm),
               jobs: JobManager = Depends(get_advice_jobs), settings: Settings = Depends(get_settings)) -> AdviceOut:
    if body.backend and get_suggest_llm not in request.app.dependency_overrides:
        llm = suggest_llm_for(settings, body.backend)
    as_of = body.as_of or data.market.latest_date()
    if as_of is None:
        raise HTTPException(status_code=503, detail=f"{data.market.name} has no prices")
    try:
        req = StockRequest(ticker=body.ticker, as_of=as_of, horizon=body.horizon, risk_level=body.risk_level, goal=body.goal, holdings=body.holdings,
                           cash_pkr=body.cash_pkr, new_cash_pkr=body.new_cash_pkr)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="; ".join(str(e.get("msg", e)) for e in exc.errors())) from None
    wait_for_warm(request.app, settings.advisor_warm_wait_s)
    timings: dict = {}
    t0 = time.perf_counter()
    try:
        plan = build_stock(req, data, timings=timings)
    except StockInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    timings["code"] = time.perf_counter() - t0
    first = code_stock_advice("pending", req, plan, settings, timings)
    no_model = "" if llm is not None else model_off_reason(settings, body.backend)
    ex_llm, ex_reason = explain_build(body.backend)
    source = DebateSource(debate_repo, settings, llm, store_factory, off_reason=no_model, evidence_key=evidence_key)
    key = hashlib.sha256(json.dumps(["stock", req.model_dump(mode="json"), data.market.name, body.backend], sort_keys=True).encode()).hexdigest()
    job, reused = jobs.submit_once(stock_job(first, data, source, ex_llm, settings, request.app, no_model, ex_reason), kind="stock", key=key)
    store = advice_store(request.app)
    advice = store.setdefault(job.job_id, first.model_copy(update={"advice_id": job.job_id}))
    return AdviceOut(job=jobs.get(job.job_id) or job, advice=advice, reused="running" if reused else None)


# --- Q3, the portfolio advisor (B5b, D52) ---------------------------------------------------------------------------------------------------
class PortfolioIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date | None = Field(None, description="a trading day in the data; default: the newest")
    horizon: Horizon | None = None
    risk_level: str | None = Field(None, description="for this review: Conservative / Balanced / Growth (app) or conservative / moderate / aggressive; "
                                                     "may differ from the profile's")
    goal: str | None = Field(None, description="for this review: preserve / income / growth / stability / balanced")
    holdings: list[HoldingIn] = Field(default_factory=list, max_length=200, description="ticker, lots, avg_cost_pkr (per share)")
    cash_pkr: float = Field(0.0, ge=0)
    new_cash_pkr: float = Field(0.0, ge=0)
    review: Review = Field("interactive", description="interactive: at most ADVISOR_PORTFOLIO_K_INTERACTIVE new debates; deep: _K_DEEP")
    backend: Literal["local", "claude", "codex"] | None = Field(None, description="model backend for new debates and the explanation")


class IntakeOut(BaseModel):
    """P3_INTAKE: a field the review needs is missing. No job is started and no model is called."""
    needs_intake: Literal[True] = True
    missing: list[str]
    questions: list[IntakeQuestion]
    warning: str = AI_WARNING


def portfolio_job(advice: PortfolioAdvice, data: AdvisorData, source: DebateSource, explain_llm, settings: Settings, app: FastAPI,
                  no_model_reason: str, explain_reason: str, check: bool = False):
    work = run_portfolio_check if check else run_portfolio_debates_and_explain

    def run(report: Reporter) -> str:
        store = advice_store(app)
        store.setdefault(report.id, advice.model_copy(update={"advice_id": report.id}))
        progress = lambda stage, text, step=0, total=0: report(stage, text, step, total)          # noqa: E731
        final = work(store[report.id], data, source, explain_llm, settings, progress, no_model_reason, explain_reason)
        store[report.id] = final
        if source.stopped:
            raise JobFailed(f"the model stopped during the debates: {source.stopped}. The review was still built from the stored runs and the "
                            f"debates that finished; trades left without a debate are marked not yet fully checked.",
                            source.stopped_kind or "model_error", report.id, source.resets_at)
        return report.id
    return run


def _sources(request: Request, settings: Settings, backend, llm, debate_repo, store_factory, evidence_key, explain_build):
    if backend and get_suggest_llm not in request.app.dependency_overrides:
        llm = suggest_llm_for(settings, backend)
    no_model = "" if llm is not None else model_off_reason(settings, backend)
    ex_llm, ex_reason = explain_build(backend)
    source = DebateSource(debate_repo, settings, llm, store_factory, off_reason=no_model, evidence_key=evidence_key)
    return source, no_model, ex_llm, ex_reason


@router.post("/advise/portfolio", response_model=Union[AdviceOut, IntakeOut])
def post_portfolio(body: PortfolioIn, request: Request, data: AdvisorData = Depends(get_advisor_data),
                   debate_repo: DebateRepository = Depends(get_repository), llm: LLM | None = Depends(get_suggest_llm),
                   store_factory=Depends(get_store_factory), evidence_key=Depends(get_evidence_key), explain_build=Depends(get_explain_llm),
                   jobs: JobManager = Depends(get_advice_jobs), settings: Settings = Depends(get_settings)) -> AdviceOut | IntakeOut:
    missing = missing_intake(body.model_dump(mode="json"))
    if missing:
        return IntakeOut(missing=missing, questions=intake_questions(missing))
    as_of = body.as_of or data.market.latest_date()
    if as_of is None:
        raise HTTPException(status_code=503, detail=f"{data.market.name} has no prices")
    try:
        req = PortfolioRequest(as_of=as_of, horizon=body.horizon, risk_level=body.risk_level, goal=body.goal, holdings=body.holdings,
                               cash_pkr=body.cash_pkr, new_cash_pkr=body.new_cash_pkr, review=body.review)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="; ".join(str(e.get("msg", e)) for e in exc.errors())) from None
    wait_for_warm(request.app, settings.advisor_warm_wait_s)
    timings: dict = {}
    t0 = time.perf_counter()
    try:
        plan = build_portfolio(req, data, timings=timings)
    except PortfolioInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    timings["code"] = time.perf_counter() - t0
    first = code_portfolio_advice("pending", req, plan, settings, timings)
    source, no_model, ex_llm, ex_reason = _sources(request, settings, body.backend, llm, debate_repo, store_factory, evidence_key, explain_build)
    key = hashlib.sha256(json.dumps(["portfolio", req.model_dump(mode="json"), data.market.name, body.backend], sort_keys=True).encode()).hexdigest()
    job, reused = jobs.submit_once(portfolio_job(first, data, source, ex_llm, settings, request.app, no_model, ex_reason), kind="portfolio", key=key)
    store = advice_store(request.app)
    advice = store.setdefault(job.job_id, first.model_copy(update={"advice_id": job.job_id}))
    return AdviceOut(job=jobs.get(job.job_id) or job, advice=advice, reused="running" if reused else None)


class CheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    backend: Literal["local", "claude", "codex"] | None = Field(None, description="model backend for new debates and the explanation")


@router.post("/advise/portfolio/{job_id}/check", response_model=AdviceOut)
def post_portfolio_check(job_id: str, request: Request, body: CheckIn | None = None, data: AdvisorData = Depends(get_advisor_data),
                         debate_repo: DebateRepository = Depends(get_repository), llm: LLM | None = Depends(get_suggest_llm),
                         store_factory=Depends(get_store_factory), evidence_key=Depends(get_evidence_key),
                         explain_build=Depends(get_explain_llm), jobs: JobManager = Depends(get_advice_jobs),
                         settings: Settings = Depends(get_settings)) -> AdviceOut:
    """"Check these too": debate the trades the review left not yet fully checked (at most ADVISOR_PORTFOLIO_K_DEEP new debates)."""
    j = jobs.get(job_id)
    advice = advice_store(request.app).get(job_id)
    if j is None or advice is None:
        raise HTTPException(status_code=404, detail=f"no advice job {job_id!r} (jobs are kept in memory until the server restarts)")
    if advice.kind != "portfolio":
        raise HTTPException(status_code=409, detail=f"job {job_id!r} is {advice.kind} advice; only a portfolio review can be checked further")
    if j.status in ("queued", "running") or advice.stage != "final":
        raise HTTPException(status_code=409, detail="the review is still running; ask again when its job is done")
    if not advice.not_yet_checked:
        raise HTTPException(status_code=409, detail="every trade of this review is already checked: there is nothing left to debate")
    backend = body.backend if body is not None else None
    source, no_model, ex_llm, ex_reason = _sources(request, settings, backend, llm, debate_repo, store_factory, evidence_key, explain_build)
    start = advice.model_copy(update={"advice_id": "pending", "stage": "code", "timings_s": {}})
    key = hashlib.sha256(json.dumps(["portfolio_check", job_id, advice.not_yet_checked, backend], sort_keys=True).encode()).hexdigest()
    job, reused = jobs.submit_once(portfolio_job(start, data, source, ex_llm, settings, request.app, no_model, ex_reason, check=True),
                                   kind="portfolio_check", key=key)
    store = advice_store(request.app)
    out = store.setdefault(job.job_id, start.model_copy(update={"advice_id": job.job_id}))
    return AdviceOut(job=jobs.get(job.job_id) or job, advice=out, reused="running" if reused else None)
