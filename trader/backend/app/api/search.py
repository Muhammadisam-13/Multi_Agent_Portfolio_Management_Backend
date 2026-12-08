"""The two search bars (D42): POST /route says whether a question is a data lookup or an analysis (rules, no model call); POST /lookup answers a
data question from the snapshot, with a short model answer on the chosen backend when one is set up. An analysis question sent to /lookup is not
answered there (no tokens spent): the reply says `redirect: "analysis"` with the reason, and the app offers the debate instead (`force: true` to get
the data anyway). The API never fetches live (D11): everything comes from the frozen snapshot.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.evidence import AI_WARNING, get_evidence_store
from app.core.config import Settings, get_settings
from app.data.tickers import load_universe
from app.evidence.store import EvidenceStore
from app.llm import get_llm
from app.llm.backends import settings_for_backend
from app.llm.base import LLM, LLMUnavailable
from app.search.lookup import DEFAULT_WINDOW, MAX_WINDOW, LookupResult, run_lookup
from app.search.router import route_question

router = APIRouter(tags=["search"])
MODEL_KNOWLEDGE_NOTE = ("Model knowledge is the model's own background, not from our dated data: it may be out of date or wrong. "
                        "Every price and date shown comes from the snapshot, with its evidence id.")


class RouteIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class RouteOut(BaseModel):
    route: Literal["lookup", "analysis"]
    reason: str
    tickers: list[str]
    dates: list[date]
    window_days: int | None


@router.post("/route", response_model=RouteOut)
def post_route(body: RouteIn) -> RouteOut:
    d = route_question(body.text)
    return RouteOut(route=d.route, reason=d.reason, tickers=d.tickers, dates=d.dates, window_days=d.window_days)  # type: ignore[arg-type]


class LookupIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    ticker: str | None = Field(default=None, max_length=12)         # overrides the stock found in the text
    as_of: date | None = None                                        # None = the newest date in the snapshot
    window_days: int | None = Field(default=None, ge=1, le=MAX_WINDOW)
    backend: Literal["local", "claude", "codex"] | None = None
    effort: Literal["low", "medium", "high"] | None = None           # Codex only: reasoning effort for the model answer
    use_model: bool = True                                           # false = the dated facts only, no model call
    allow_model_knowledge: bool = True
    force: bool = False                                              # answer even when the question reads as an analysis


class LookupOut(BaseModel):
    redirect: Literal["analysis"] | None = None
    route: RouteOut
    result: LookupResult | None = None
    model_note: str = ""                                             # why no model answer, when there is none
    warning: str = AI_WARNING
    note: str = MODEL_KNOWLEDGE_NOTE


def get_lookup_llm(settings: Settings = Depends(get_settings)) -> Callable[[str | None], LLM | None]:
    """A function backend -> LLM, or None when the backend cannot be used (the reason comes from `lookup_model_problem`). Tests override this."""
    def build(backend: str | None, effort: str | None = None) -> LLM | None:
        s = settings_for_backend(settings, backend, effort)
        if s.llm_provider == "fake":
            return None
        return get_llm(s)
    return build


@router.post("/lookup", response_model=LookupOut)
def post_lookup(body: LookupIn, request: Request, store: EvidenceStore = Depends(get_evidence_store),
                settings: Settings = Depends(get_settings)) -> LookupOut:
    d = route_question(body.text)
    route = RouteOut(route=d.route, reason=d.reason, tickers=d.tickers, dates=d.dates, window_days=d.window_days)  # type: ignore[arg-type]
    if d.route == "analysis" and not body.force:
        return LookupOut(redirect="analysis", route=route)
    ticker = (body.ticker or (d.tickers[0] if d.tickers else "")).strip().upper()
    info = load_universe().get(ticker) if ticker else None
    if not ticker:
        raise HTTPException(status_code=422, detail="Name a stock in the question (for example OGDC or Oil and Gas Development), or pick one.")
    if info is None:
        raise HTTPException(status_code=404, detail=f"unknown ticker {ticker!r}: it is not in the configured universe")
    if not store.has_ticker(ticker):
        raise HTTPException(status_code=503, detail=f"{ticker} is in the universe but not in snapshot {store.snapshot_name}")
    latest = store.latest_date()
    as_of = body.as_of or latest
    if as_of is None or (latest is not None and as_of > latest):
        raise HTTPException(status_code=422, detail=f"as_of {as_of} is after the newest data in snapshot {store.snapshot_name} ({latest})")
    window = body.window_days or d.window_days or DEFAULT_WINDOW
    llm, model_note = None, ""
    if body.use_model:
        factory = request.app.dependency_overrides.get(get_lookup_llm)
        build = factory() if factory is not None else get_lookup_llm(settings)
        try:
            llm = build(body.backend, body.effort) if body.effort else build(body.backend)
        except LLMUnavailable as exc:
            model_note = f"No model answer: {exc}"
        if llm is None and not model_note:
            model_note = "No model answer: no model backend is set up (LLM_PROVIDER is 'fake'). The dated facts below are complete."
    else:
        model_note = "Facts only: no model was asked."
    result = run_lookup(store, body.text, ticker, info.company_name, as_of, window, llm, around=[x for x in d.dates if x <= as_of],
                        allow_model_knowledge=body.allow_model_knowledge)
    if result.model_error:
        model_note = f"No model answer: {result.model_error}"
    return LookupOut(route=route, result=result, model_note=model_note)
