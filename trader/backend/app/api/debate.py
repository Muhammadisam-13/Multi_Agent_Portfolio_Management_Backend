"""Debate endpoints (Prompt 6, Prompt 7): POST /debate, GET /debate/{run_id}, GET /debate/{run_id}/faithfulness, GET /debates.

POST runs the bull / bear / judge debate on the frozen snapshot (never fetches live) with the configured model and stores the run, failed ones too. By default
(`faithful: true`) the faithfulness layer runs on top at `level` (L0, L1 or L2; default FAITH_LEVEL) and the run carries `faithfulness`, `plain_prediction` and
`final_prediction`; `faithful: false` gives the plain debate only. GET .../faithfulness returns the report alone (404 when the run has none).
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
from app.faithfulness.pipeline import run_faithful_debate
from app.faithfulness.report import FaithfulnessReport, Level
from app.llm import get_llm
from app.llm.backends import settings_for_backend
from app.llm.base import LLM, LLMUnavailable

router = APIRouter(tags=["debate"])

PLAIN_NOTE = ("A plain debate: the answers were checked for their shape only. Whether the cited evidence exists and says what the claims say was not checked, "
              "so read the claims and flags yourself. A prediction is an average with a range; some picks will lose.")
FAITHFUL_NOTE = ("The faithfulness layer checked this debate: `faithfulness` lists every score (0 to 1, with its definition), the checks that could not run, the "
                 "concrete issues, the retry and what the policy did. `plain_prediction` is the debate's own answer, `final_prediction` the one after the layer "
                 "(it is never more confident than the plain one). A score says how well the reasoning rests on the cited evidence, not whether the call is right. "
                 "A prediction is an average with a range; some picks will lose.")


def note_for(run: DebateRun) -> str:
    return FAITHFUL_NOTE if run.faithfulness is not None else PLAIN_NOTE


def get_repository(request: Request, settings: Settings = Depends(get_settings)) -> DebateRepository:
    cache = request.app.state.__dict__.setdefault("debate_repos", {})
    key = database_url(settings)
    if key not in cache:
        cache[key] = DebateRepository(make_engine(settings))
    return cache[key]


def build_debate_llm(settings: Settings, backend: str | None = None, effort: str | None = None) -> LLM:
    """The model of `backend` (local, claude, codex; None = LLM_BACKEND, else LLM_PROVIDER) with the debate's own answer size. 503 when it cannot be built."""
    settings = settings_for_backend(settings, backend, effort)
    if settings.llm_provider == "fake":
        raise HTTPException(status_code=503, detail="LLM_PROVIDER is 'fake', which cannot debate. Set LLM_PROVIDER and LLM_MODEL (and the key) in backend/.env, "
                                                    "or pick a backend (local, claude, codex).")
    try:
        return get_llm(settings.model_copy(update={"llm_max_output_tokens": settings.debate_max_output_tokens}))
    except LLMUnavailable as exc:
        name = f"The {backend} backend" if backend else "The configured model"
        raise HTTPException(status_code=503, detail=f"{name} cannot be used: {exc}") from exc


def get_debate_llm(settings: Settings = Depends(get_settings)) -> LLM:
    """The default model (no `backend` in the request). Tests override this dependency."""
    return build_debate_llm(settings)


def get_backend_llm(settings: Settings = Depends(get_settings)):
    """A function backend -> LLM, for a request that names its backend. Tests override this dependency."""
    return lambda backend, effort=None: build_debate_llm(settings, backend, effort)


def _resolve(request: Request, dep, settings: Settings):
    """Call a dependency lazily (only the one the request needs), honouring test overrides."""
    override = request.app.dependency_overrides.get(dep)
    return override() if override is not None else dep(settings)


class DebateRequest(BaseModel):
    ticker: str = Field(min_length=1, max_length=12)
    as_of: date | None = None
    horizon_days: Literal[1, 2, 5]
    question: str | None = Field(default=None, max_length=MAX_QUESTION_CHARS)
    faithful: bool = True                                   # run the faithfulness layer on top of the plain debate
    level: Level | None = None                              # L0 (deterministic), L1 (+ one claim-support call), L2 (+ flip and consistency reruns); default FAITH_LEVEL
    backend: Literal["local", "claude", "codex"] | None = None  # which model backend runs every call of this debate; None = LLM_BACKEND (else LLM_PROVIDER)
    effort: Literal["low", "medium", "high"] | None = None      # Codex only: reasoning effort of every call of this debate; None = CODEX_REASONING_EFFORT / the CLI's setting


class DebateOut(BaseModel):
    run: DebateRun
    warning: str
    note: str


class FaithfulnessOut(BaseModel):
    run_id: str
    report: FaithfulnessReport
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
    faith_level: str | None = None                          # None: a plain run
    faith_composite: float | None = None
    faith_contested: bool | None = None                      # a kept retry decided another direction than the plain debate (Prompt 7b); None for a plain run
    final_direction: str | None = None
    final_abstained: bool | None = None
    final_confidence: float | None = None


class DebateList(BaseModel):
    count: int
    warning: str
    runs: list[DebateSummary]


_STATUS = {"quota_exhausted": 503, "rate_limited": 503, "provider_unreachable": 503, "auth_error": 503, "model_not_found": 503, "unavailable": 503,
           "invalid_output": 502}


@router.post("/debate", response_model=DebateOut)
def post_debate(body: DebateRequest, request: Request, store: EvidenceStore = Depends(get_evidence_store),
                repo: DebateRepository = Depends(get_repository), settings: Settings = Depends(get_settings)):
    info = _known(body.ticker)
    if not store.has_ticker(info.ticker):
        raise HTTPException(status_code=503, detail=f"{info.ticker} is in the universe but not in snapshot {store.snapshot_name}; rebuild it including the ticker")
    if body.backend:
        make = _resolve(request, get_backend_llm, settings)
        llm: LLM = make(body.backend, body.effort) if body.effort else make(body.backend)
    else:
        llm = _resolve(request, get_debate_llm, settings)
    try:
        if body.faithful:
            run = run_faithful_debate(info.ticker, body.as_of, body.horizon_days, llm, settings, store, body.question, level=body.level)
        else:
            run = run_debate(info.ticker, body.as_of, body.horizon_days, llm, settings, store, body.question)
    except DebateInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    repo.save(run)
    if run.status == "failed":
        code = _STATUS.get(run.error_kind or "", 500)
        return JSONResponse(status_code=code, content={"detail": run.error, "error_kind": run.error_kind, "run_id": run.run_id})
    return DebateOut(run=run, warning=AI_WARNING, note=note_for(run))


@router.get("/debate/{run_id}", response_model=DebateOut)
def get_debate(run_id: str, repo: DebateRepository = Depends(get_repository)) -> DebateOut:
    run = repo.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"no debate run {run_id!r}")
    return DebateOut(run=run, warning=AI_WARNING, note=note_for(run))


@router.get("/debate/{run_id}/faithfulness", response_model=FaithfulnessOut)
def get_faithfulness(run_id: str, repo: DebateRepository = Depends(get_repository)) -> FaithfulnessOut:
    run = repo.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"no debate run {run_id!r}")
    if run.faithfulness is None:
        raise HTTPException(status_code=404, detail=f"debate run {run_id!r} has no faithfulness report (a plain run, or a failed one); "
                                                    f"run it with faithful=true, or apply the layer: python -m app.faithfulness.apply --run-id {run_id}")
    return FaithfulnessOut(run_id=run.run_id, report=run.faithfulness, warning=AI_WARNING, note=FAITHFUL_NOTE)


@router.get("/debates", response_model=DebateList)
def list_debates(ticker: str | None = None, limit: int = Query(20, ge=1, le=200), repo: DebateRepository = Depends(get_repository)) -> DebateList:
    info = _known(ticker) if ticker else None
    runs = repo.list(info.ticker if info else None, limit)
    return DebateList(count=len(runs), warning=AI_WARNING, runs=[
        DebateSummary(run_id=r.run_id, created_at=r.created_at.isoformat(), ticker=r.ticker, as_of=r.as_of, horizon_days=r.horizon_days, status=r.status,
                      error_kind=r.error_kind, direction=r.prediction.direction if r.prediction else None, abstained=r.prediction.abstained if r.prediction else None,
                      confidence=r.prediction.confidence if r.prediction else None, expected_move_pct=r.prediction.expected_move_pct if r.prediction else None,
                      provider=r.provider, model=r.model, outcome_recorded=r.outcome is not None,
                      faith_level=r.faithfulness.level if r.faithfulness else None, faith_composite=r.faithfulness.composite if r.faithfulness else None,
                      faith_contested=r.faithfulness.contested if r.faithfulness else None,
                      final_direction=r.final_prediction.direction if r.final_prediction else None,
                      final_abstained=r.final_prediction.abstained if r.final_prediction else None,
                      final_confidence=r.final_prediction.confidence if r.final_prediction else None) for r in runs])
