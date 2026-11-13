"""Debate endpoints (Prompt 6): POST /debate, GET /debate/{run_id}, GET /debates.

POST runs the plain bull / bear / judge debate on the frozen snapshot (never fetches live) with the configured model and stores the run, failed ones too.
Errors: 404 unknown ticker (not in the universe) or run; 422 bad input (horizon not 1, 2 or 5, bad date, as_of after the newest data, a question over 500 characters);
503 the snapshot is unusable, the ticker is not in it, the model is unreachable, rate-limited or out of daily quota (the message says when the count restarts);
502 the model's output was still invalid after the corrective retry. Every error body has `detail` and, when a run was stored, `run_id`.
Every success carries the AI warning.
"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.agents.debate import MAX_QUESTION_CHARS, DebateInputError, run_debate
from app.agents.schemas import DebateRun
from app.agents.storage import DebateRepository
from app.api.evidence import AI_WARNING, get_evidence_store
from app.api.quant import _known
from app.core.config import Settings, get_settings
from app.db import database_url, make_engine
from app.evidence.store import EvidenceStore
from app.llm import get_llm
from app.llm.base import LLM, LLMUnavailable

router = APIRouter(tags=["debate"])

NOTE = ("A plain debate: the answers were checked for their shape only. Whether the cited evidence exists and says what the claims say is checked by the faithfulness layer "
        "(not built yet), so read the claims and flags yourself. A prediction is an average with a range; some picks will lose.")


def get_repository(request: Request, settings: Settings = Depends(get_settings)) -> DebateRepository:
    cache = request.app.state.__dict__.setdefault("debate_repos", {})
    key = database_url(settings)
    if key not in cache:
        cache[key] = DebateRepository(make_engine(settings))
    return cache[key]


def get_debate_llm(settings: Settings = Depends(get_settings)) -> LLM:
    """The configured model with the debate's own answer size (a reasoning model needs room). Tests override this dependency."""
    if settings.llm_provider == "fake":
        raise HTTPException(status_code=503, detail="LLM_PROVIDER is 'fake', which cannot debate. Set LLM_PROVIDER and LLM_MODEL (and the key) in backend/.env.")
    try:
        return get_llm(settings.model_copy(update={"llm_max_output_tokens": settings.debate_max_output_tokens}))
    except LLMUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


class DebateRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=12)
    as_of: date | None = None
    horizon_days: Literal[1, 2, 5]
    question: str | None = Field(default=None, max_length=MAX_QUESTION_CHARS)


class DebateOut(BaseModel):
    run: DebateRun
    warning: str
    note: str


class DebateSummary(BaseModel):
    run_id: str
    created_at: str
    ticker: str
    as_of: date
    horizon_days: int
    status: str
    error_kind: str | None
    direction: str | None
    abstained: bool | None
    confidence: float | None
    expected_move_pct: float | None
    provider: str
    model: str
    outcome_recorded: bool


class DebateList(BaseModel):
    count: int
    warning: str
    runs: list[DebateSummary]


_STATUS = {"quota_exhausted": 503, "rate_limited": 503, "provider_unreachable": 503, "auth_error": 503, "model_not_found": 503, "unavailable": 503,
           "invalid_output": 502}


@router.post("/debate", response_model=DebateOut)
def post_debate(body: DebateRequest, store: EvidenceStore = Depends(get_evidence_store), llm: LLM = Depends(get_debate_llm),
                repo: DebateRepository = Depends(get_repository), settings: Settings = Depends(get_settings)):
    info = _known(body.ticker)
    if not store.has_ticker(info.ticker):
        raise HTTPException(status_code=503, detail=f"{info.ticker} is in the universe but not in snapshot {store.snapshot_name}; rebuild it including the ticker")
    try:
        run = run_debate(info.ticker, body.as_of, body.horizon_days, llm, settings, store, body.question)
    except DebateInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    repo.save(run)
    if run.status == "failed":
        code = _STATUS.get(run.error_kind or "", 500)
        return JSONResponse(status_code=code, content={"detail": run.error, "error_kind": run.error_kind, "run_id": run.run_id})
    return DebateOut(run=run, warning=AI_WARNING, note=NOTE)


@router.get("/debate/{run_id}", response_model=DebateOut)
def get_debate(run_id: str, repo: DebateRepository = Depends(get_repository)) -> DebateOut:
    run = repo.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"no debate run {run_id!r}")
    return DebateOut(run=run, warning=AI_WARNING, note=NOTE)


@router.get("/debates", response_model=DebateList)
def list_debates(ticker: str | None = None, limit: int = Query(20, ge=1, le=200), repo: DebateRepository = Depends(get_repository)) -> DebateList:
    info = _known(ticker) if ticker else None
    runs = repo.list(info.ticker if info else None, limit)
    return DebateList(count=len(runs), warning=AI_WARNING, runs=[
        DebateSummary(run_id=r.run_id, created_at=r.created_at.isoformat(), ticker=r.ticker, as_of=r.as_of, horizon_days=r.horizon_days, status=r.status,
                      error_kind=r.error_kind, direction=r.prediction.direction if r.prediction else None, abstained=r.prediction.abstained if r.prediction else None,
                      confidence=r.prediction.confidence if r.prediction else None, expected_move_pct=r.prediction.expected_move_pct if r.prediction else None,
                      provider=r.provider, model=r.model, outcome_recorded=r.outcome is not None) for r in runs])
