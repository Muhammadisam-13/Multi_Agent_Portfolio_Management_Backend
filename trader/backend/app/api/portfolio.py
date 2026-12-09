"""Profile, suggestions, paper portfolio and outcomes (Prompt 8, D38).

    GET/PUT /profile, GET/POST /holdings, PUT/DELETE /holdings/{id}, GET /questionnaire, POST /questionnaire/score,
    POST /suggest (returns a job id at once), GET /jobs/{id}, GET /suggestions/{id}, GET /suggestions?limit=,
    POST /paper/accept {suggestion_id}, GET /paper/portfolio, POST /outcomes/resolve {suggestion_id}, GET /outcomes/summary.
Errors: 404 unknown ticker, holding, job or suggestion; 422 bad input (horizon not 1, 2 or 5, as_of after the data, an unknown sector, a suggestion
accepted twice, an outcome whose later data is missing); 503 the snapshot is unusable. Every response carries the AI warning.
POST /suggest never fetches data. It calls a model only when LLM_PROVIDER is a real provider and SUGGEST_STORED_ONLY is false; otherwise only stored
debate runs are used and a stock without one is NO ACTION with that reason.
"""

import hashlib
import json
import time
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.agents.storage import DebateRepository
from app.api.debate import get_repository
from app.api.evidence import AI_WARNING
from app.api.quant import _known, get_reader
from app.core.config import Settings, get_settings
from app.data.tickers import load_universe
from app.db import database_url, make_engine
from app.eval.outcomes import OutcomeNotReady, resolve, summary
from app.faithfulness.report import Level
from app.llm.backends import settings_for_backend
from app.llm import get_llm
from app.llm.base import LLM, LLMUnavailable
from app.portfolio.builder import build_suggestion
from app.portfolio.debates import DebateSource, bundle_key
from app.portfolio.jobs import Job, JobFailed, JobManager, Reporter
from app.portfolio.market import MarketData, MarketDataError
from app.portfolio.prices_db import DbPriceFrames, PriceDbError, prices_from_database
from app.portfolio.paper import PaperBook, PaperError
from app.portfolio.risk import params_for, questions_out, score
from app.portfolio.schemas import NOTICE, SHARIAH_MESSAGE, Holding, PortfolioSuggestion, Profile
from app.portfolio.tables import PortfolioRepository
from app.schemas import MACRO

router = APIRouter(tags=["portfolio"])
SECTORS = sorted({s.sector for s in load_universe().stocks})


def get_portfolio_repo(request: Request, settings: Settings = Depends(get_settings)) -> PortfolioRepository:
    cache = request.app.state.__dict__.setdefault("portfolio_repos", {})
    key = database_url(settings)
    if key not in cache:
        cache[key] = PortfolioRepository(make_engine(settings))
    return cache[key]


def get_market(request: Request, settings: Settings = Depends(get_settings)) -> MarketData:
    """Prices for /suggest, the paper portfolio and the outcomes. With the database settings (EVIDENCE_SOURCE=mizan, MIZAN_EVIDENCE_SOURCE=database,
    MIZAN_DATABASE_URL) they come from evidence.prices for every ticker of the Mizan snapshot plus universe.json; otherwise from our own snapshot files.
    The builder still only proposes universe.json stocks (and held or named ones), and it only ever sees the frames cut at as_of."""
    if prices_from_database(settings):
        return _db_market(request, settings)
    reader = get_reader(request, settings)
    cache = request.app.state.__dict__.setdefault("market_cache", {})
    key = (reader.folder, id(reader))
    if cache.get("key") != key:
        cache.clear()
        cache.update(key=key, market=MarketData.from_reader(reader, load_universe().tickers(), settings))
    return cache["market"]


def _db_market(request: Request, settings: Settings) -> MarketData:
    """MarketData from evidence.prices, rebuilt when older than MIZAN_PRICE_CACHE_TTL_S (so newly loaded prices show). 503 when unreadable."""
    from app.api.evidence import _mizan_store
    store = _mizan_store(request.app, settings)                  # 503 itself when the snapshot cannot be read
    state = request.app.state.__dict__
    cache = state.setdefault("db_market_cache", {})
    key = (settings.mizan_database_url, settings.mizan_snapshot_name, store.snapshot_name)
    now = time.monotonic()
    if cache.get("key") != key or now - cache.get("at", 0.0) >= settings.mizan_price_cache_ttl_s:
        if state.get("db_price_frames_key") != key:
            state["db_price_frames"] = DbPriceFrames.from_settings(settings)
            state["db_price_frames_key"] = key
        tickers = sorted((store.index.tickers() - {MACRO}) | set(load_universe().tickers()))
        try:
            market = MarketData.from_database(state["db_price_frames"], tickers, settings, store.index.ids())
        except (PriceDbError, MarketDataError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        cache.update(key=key, at=now, market=market)
    return cache["market"]


def get_jobs(request: Request) -> JobManager:
    return request.app.state.__dict__.setdefault("jobs", JobManager())


def model_off_reason(settings: Settings, backend: str | None = None) -> str:
    """Why /suggest will not call a model, in words ("" when it may). `backend` = local, claude or codex (None = LLM_BACKEND, else LLM_PROVIDER)."""
    settings = settings_for_backend(settings, backend)
    if settings.llm_provider == "fake":
        return "LLM_PROVIDER is 'fake'"
    if settings.suggest_stored_only:
        return "SUGGEST_STORED_ONLY is true"
    try:
        get_llm(settings.model_copy(update={"llm_max_output_tokens": settings.debate_max_output_tokens}))
    except LLMUnavailable as exc:
        return f"the model cannot be used: {exc}"
    return ""


def get_suggest_llm(settings: Settings = Depends(get_settings)) -> LLM | None:
    """The model for new debates, or None (stored runs only) when the provider is 'fake', SUGGEST_STORED_ONLY is set, or the model cannot be built
    (a missing key or model name: the reason is shown on every stock left without a debate, see `model_off_reason`). Tests override this."""
    return suggest_llm_for(settings, None)


def suggest_llm_for(settings: Settings, backend: str | None) -> LLM | None:
    if model_off_reason(settings, backend):
        return None
    settings = settings_for_backend(settings, backend)
    return get_llm(settings.model_copy(update={"llm_max_output_tokens": settings.debate_max_output_tokens}))


def get_store_factory(request: Request, settings: Settings = Depends(get_settings)):
    """Loads the evidence store only when a new debate needs it (in the worker thread). Tests override this.
    EVIDENCE_SOURCE=mizan: the same Mizan store POST /debate reads (files or the database, D40 / D23), so a new debate in a suggestion sees the configured
    Mizan snapshot (demo-v5) instead of our own snapshot. A store that cannot be loaded raises EvidenceStoreError with the readable reason."""
    if settings.evidence_source == "mizan":
        def mizan_factory():
            from app.api.evidence import _mizan_store
            from app.evidence.store import EvidenceStoreError
            try:
                return _mizan_store(request.app, settings)
            except HTTPException as exc:
                raise EvidenceStoreError(str(exc.detail)) from None
        return mizan_factory

    def factory():
        from app.evidence.store import EvidenceStore
        cache = request.app.state.__dict__.setdefault("suggest_store", {})
        if "store" not in cache:
            cache["store"] = EvidenceStore.load(settings)
        return cache["store"]
    return factory


def get_evidence_key(store_factory=Depends(get_store_factory), settings: Settings = Depends(get_settings)):
    """What a stored debate run must match to be reused by /suggest: the bundle_hash of the evidence the debate would read now (same store as a new
    debate). Tests of other rules override this with None (evidence not checked); tests/test_suggest_evidence.py covers the check itself."""
    return bundle_key(store_factory, settings)


def _check_tickers(tickers: list[str]) -> list[str]:
    return [_known(t).ticker for t in tickers]


def _check_profile(p: Profile) -> Profile:
    for h in p.holdings:
        _known(h.ticker)
    bad = [x for x in p.sectors_to_avoid if x not in SECTORS]
    if bad:
        raise HTTPException(status_code=422, detail=f"unknown sector(s) {bad}; use the names of the universe: {SECTORS}")
    return p


class ProfileOut(BaseModel):
    profile: Profile
    risk_params: dict
    shariah: str | None
    sectors: list[str]
    warning: str = AI_WARNING


def _profile_out(p: Profile) -> ProfileOut:
    return ProfileOut(profile=p, risk_params=params_for(p.risk_level).as_dict(), shariah=SHARIAH_MESSAGE if p.shariah_only else None, sectors=SECTORS)


@router.get("/profile", response_model=ProfileOut)
def get_profile(repo: PortfolioRepository = Depends(get_portfolio_repo)) -> ProfileOut:
    return _profile_out(repo.get_profile())


@router.put("/profile", response_model=ProfileOut)
def put_profile(body: Profile, repo: PortfolioRepository = Depends(get_portfolio_repo)) -> ProfileOut:
    if body.questionnaire_answers is not None:
        try:
            sc = score(body.questionnaire_answers)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        body = body.model_copy(update={"risk_level": sc.level, "experience_level": sc.experience_level})
    return _profile_out(repo.put_profile(_check_profile(body)))


@router.get("/holdings")
def list_holdings(repo: PortfolioRepository = Depends(get_portfolio_repo)) -> dict:
    return {"holdings": [{"id": i, **h.model_dump(mode="json")} for i, h in repo.holdings()], "warning": AI_WARNING}


@router.post("/holdings")
def add_holding(body: Holding, repo: PortfolioRepository = Depends(get_portfolio_repo)) -> dict:
    _known(body.ticker)
    hid = repo.add_holding(body)
    return {"id": hid, "holding": body, "warning": AI_WARNING}


@router.put("/holdings/{holding_id}")
def update_holding(holding_id: int, body: Holding, repo: PortfolioRepository = Depends(get_portfolio_repo)) -> dict:
    _known(body.ticker)
    if not repo.update_holding(holding_id, body):
        raise HTTPException(status_code=404, detail=f"no holding {holding_id}")
    return {"id": holding_id, "holding": body, "warning": AI_WARNING}


@router.delete("/holdings/{holding_id}")
def delete_holding(holding_id: int, repo: PortfolioRepository = Depends(get_portfolio_repo)) -> dict:
    if not repo.delete_holding(holding_id):
        raise HTTPException(status_code=404, detail=f"no holding {holding_id}")
    return {"deleted": holding_id, "warning": AI_WARNING}


@router.get("/questionnaire")
def get_questionnaire() -> dict:
    return {"questions": questions_out(), "note": "the questions, points and cut-offs are our own assumptions (docs/portfolio.md)", "warning": AI_WARNING}


class ScoreIn(BaseModel):
    answers: dict[str, int]


@router.post("/questionnaire/score")
def score_questionnaire(body: ScoreIn) -> dict:
    try:
        sc = score(body.answers)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"score": sc, "warning": AI_WARNING}


class SuggestIn(BaseModel):
    as_of: date | None = None
    horizon_days: Literal[1, 2, 5] | None = None
    max_debates: int | None = Field(default=None, ge=0, le=10)
    level: Level | None = None
    tickers: list[str] | None = Field(default=None, max_length=25, description="consider only these stocks (held stocks are always considered)")
    backend: Literal["local", "claude", "codex"] | None = Field(default=None, description="model backend for new debates; None = LLM_BACKEND, else LLM_PROVIDER")


class JobOut(BaseModel):
    job: Job
    reused: Literal["running", "stored"] | None = Field(default=None, description="set when no new work started: the same request is already running or already stored")
    warning: str = AI_WARNING


def suggest_job(profile: Profile, market: MarketData, debates: DebateSource, settings: Settings, repo: PortfolioRepository, body: SuggestIn):
    def run(report: Reporter) -> str:
        sug = build_suggestion(profile, market, debates, settings, as_of=body.as_of, horizon=body.horizon_days, level=body.level,
                               max_debates=body.max_debates, tickers=body.tickers, progress=report)
        repo.save_suggestion(sug)
        if debates.stopped:
            raise JobFailed(f"the model stopped: {debates.stopped}. A suggestion was still built from the stored runs and the debates that finished "
                            f"(suggestion {sug.suggestion_id}); stocks left without a debate are NO ACTION.", debates.stopped_kind or "model_error",
                            sug.suggestion_id, debates.resets_at)
        return sug.suggestion_id
    return run


@router.post("/suggest", response_model=JobOut)
def post_suggest(body: SuggestIn, market: MarketData = Depends(get_market), repo: PortfolioRepository = Depends(get_portfolio_repo),
                 debate_repo: DebateRepository = Depends(get_repository), llm: LLM | None = Depends(get_suggest_llm),
                 store_factory=Depends(get_store_factory), jobs: JobManager = Depends(get_jobs), settings: Settings = Depends(get_settings),
                 evidence_key=Depends(get_evidence_key), request: Request = None) -> JobOut:
    if body.backend and request is not None and get_suggest_llm not in request.app.dependency_overrides:
        llm = suggest_llm_for(settings, body.backend)             # the request names its backend (tests override get_suggest_llm instead)
    if body.tickers:
        body = body.model_copy(update={"tickers": _check_tickers(body.tickers)})
    profile = repo.get_profile()
    latest = market.latest_date()
    if body.as_of is not None and latest is not None and body.as_of > latest:
        raise HTTPException(status_code=422, detail=f"as_of {body.as_of} is after the newest price in snapshot {market.name} ({latest})")
    if body.as_of is not None and not market.has_day(body.as_of):
        raise HTTPException(status_code=422, detail=f"{body.as_of} is not a trading day in snapshot {market.name} (no stock has a price on it)")
    # Idempotent: the same profile, as_of, horizon, level, debate cap and stocks give the job that is running, or the suggestion already stored.
    as_of = body.as_of or latest
    horizon = body.horizon_days or profile.horizon_days
    level = body.level or settings.faith_level
    max_debates = settings.max_debates if body.max_debates is None else body.max_debates
    tickers = sorted({t.upper() for t in body.tickers}) if body.tickers else None
    plain = profile.model_copy(update={"updated_at": None})
    if tickers is None:
        for old in repo.list_suggestions(1000):
            if (old.as_of, old.horizon_days, old.snapshot, old.level, old.max_debates, old.profile) == (as_of, horizon, market.name, level, max_debates, plain):
                return JobOut(job=jobs.submit_done(old.suggestion_id), reused="stored")
    key = hashlib.sha256(json.dumps([plain.model_dump(mode="json"), str(as_of), horizon, level, max_debates, tickers, market.name]
                                    + ([body.backend] if body.backend else []), sort_keys=True).encode()).hexdigest()
    debates = DebateSource(debate_repo, settings, llm, store_factory, off_reason="" if llm is not None else model_off_reason(settings, body.backend),
                           evidence_key=evidence_key)
    job, reused = jobs.submit_once(suggest_job(profile, market, debates, settings, repo, body), key=key)
    return JobOut(job=job, reused="running" if reused else None)


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, jobs: JobManager = Depends(get_jobs)) -> JobOut:
    j = jobs.get(job_id)
    if j is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r} (jobs are kept in memory until the server restarts)")
    return JobOut(job=j)


class SuggestionOut(BaseModel):
    suggestion: PortfolioSuggestion
    warning: str = AI_WARNING


@router.get("/suggestions/{suggestion_id}", response_model=SuggestionOut)
def get_suggestion(suggestion_id: str, repo: PortfolioRepository = Depends(get_portfolio_repo)) -> SuggestionOut:
    sug = repo.get_suggestion(suggestion_id)
    if sug is None:
        raise HTTPException(status_code=404, detail=f"no suggestion {suggestion_id!r}")
    return SuggestionOut(suggestion=sug)


@router.get("/suggestions")
def list_suggestions(limit: int = Query(20, ge=1, le=200), repo: PortfolioRepository = Depends(get_portfolio_repo)) -> dict:
    rows = repo.list_suggestions(limit)
    return {"count": len(rows), "warning": AI_WARNING, "suggestions": [
        {"suggestion_id": s.suggestion_id, "created_at": s.created_at, "as_of": s.as_of, "horizon_days": s.horizon_days, "snapshot": s.snapshot,
         "level": s.level, "actions": {a.ticker: a.action for a in s.actions}, "outcome_recorded": s.outcome is not None, "notice": s.notice} for s in rows]}


class AcceptIn(BaseModel):
    suggestion_id: str


@router.post("/paper/accept")
def paper_accept(body: AcceptIn, repo: PortfolioRepository = Depends(get_portfolio_repo), market: MarketData = Depends(get_market),
                 settings: Settings = Depends(get_settings)) -> dict:
    sug = repo.get_suggestion(body.suggestion_id)
    if sug is None:
        raise HTTPException(status_code=404, detail=f"no suggestion {body.suggestion_id!r}")
    try:
        state = PaperBook(repo.engine, market, settings).accept(sug)
    except PaperError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"paper": state, "notice": NOTICE, "warning": AI_WARNING}


@router.get("/paper/portfolio")
def paper_portfolio(repo: PortfolioRepository = Depends(get_portfolio_repo), market: MarketData = Depends(get_market),
                    settings: Settings = Depends(get_settings)) -> dict:
    book = PaperBook(repo.engine, market, settings)
    book.update()
    return {"paper": book.state(), "notice": NOTICE, "warning": AI_WARNING}


class ResolveIn(BaseModel):
    suggestion_id: str | None = None
    as_of: date | None = None          # resolve every stored suggestion of this as_of (what the testkit uses)


@router.post("/outcomes/resolve")
def outcomes_resolve(body: ResolveIn, repo: PortfolioRepository = Depends(get_portfolio_repo), debate_repo: DebateRepository = Depends(get_repository),
                     market: MarketData = Depends(get_market), settings: Settings = Depends(get_settings)) -> dict:
    if (body.suggestion_id is None) == (body.as_of is None):
        raise HTTPException(status_code=422, detail="give exactly one of suggestion_id and as_of")
    if body.suggestion_id is not None:
        sug = repo.get_suggestion(body.suggestion_id)
        if sug is None:
            raise HTTPException(status_code=404, detail=f"no suggestion {body.suggestion_id!r}")
        try:
            out = resolve(sug, market, settings, debate_repo, repo)
        except OutcomeNotReady as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"outcome": out, "warning": AI_WARNING}
    sugs = [s for s in repo.list_suggestions(1000) if s.as_of == body.as_of]
    if not sugs:
        raise HTTPException(status_code=404, detail=f"no stored suggestion with as_of {body.as_of}")
    done, refused = [], []
    for sug in sugs:
        try:
            done.append(resolve(sug, market, settings, debate_repo, repo))
        except OutcomeNotReady as exc:
            refused.append({"suggestion_id": sug.suggestion_id, "reason": str(exc)})
    if not done:
        raise HTTPException(status_code=422, detail="; ".join(r["reason"] for r in refused))
    return {"outcomes": done, "refused": refused, "warning": AI_WARNING}


@router.get("/outcomes/summary")
def outcomes_summary(repo: PortfolioRepository = Depends(get_portfolio_repo)) -> dict:
    return {"summary": summary(repo.list_suggestions(1000)), "warning": AI_WARNING}
