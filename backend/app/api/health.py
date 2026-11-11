"""GET /health: is the backend up, and which model provider and fetch mode it is using."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import __version__
from app.core.config import Settings, get_settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str
    llm_provider: str
    live_fetch: bool


@router.get("/health", response_model=HealthResponse)
def health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    return HealthResponse(status="ok", version=__version__, llm_provider=settings.llm_provider,
                          live_fetch=settings.live_fetch)
