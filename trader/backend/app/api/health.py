"""GET /health: is the backend up, which model provider and fetch mode it is using, and which snapshot it reads (name and newest date).

snapshot_name and as_of are null when no usable snapshot is found: /health still answers 200, because it says whether the backend is up.
"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app import __version__
from app.api.quant import get_reader
from app.core.config import Settings, get_settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str
    llm_provider: str
    live_fetch: bool
    snapshot_name: str | None = None
    as_of: date | None = None      # the newest date in the snapshot


@router.get("/health", response_model=HealthResponse)
def health(request: Request, settings: Settings = Depends(get_settings)) -> HealthResponse:
    name = as_of = None
    try:
        if settings.evidence_source == "mizan":          # D39: the debate reads a Mizan snapshot through the bridge
            from app.api.evidence import get_evidence_store
            store = get_evidence_store(request, settings)
            name, as_of = store.snapshot_name, store.latest_date()
        else:
            reader = get_reader(request, settings)
            name, as_of = reader.name, reader.latest_date()
    except HTTPException:
        pass                                    # no usable snapshot: the backend is still up
    return HealthResponse(status="ok", version=__version__, llm_provider=settings.llm_provider, live_fetch=settings.live_fetch,
                          snapshot_name=name, as_of=as_of)
