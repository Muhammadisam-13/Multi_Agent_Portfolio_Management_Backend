"""GET /model/health: which model is configured and whether the provider answers. No secrets. Cached 30 s when healthy."""

import time
from collections.abc import Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.llm import LLM, LLMError, get_llm
from app.llm.errors import mask_secrets

router = APIRouter(tags=["health"])
TTL_S = 30.0


class ModelHealthResponse(BaseModel):
    provider: str
    model: str
    reachable: bool
    message: str
    checked_at: str            # UTC time of the real check (a cached answer keeps the time it was checked)


class HealthCache:
    """Remembers the last healthy answer for TTL_S seconds. Failures are never cached, so a fix shows up at once."""

    def __init__(self, ttl_s: float = TTL_S, clock: Callable[[], float] = time.monotonic):
        self.ttl_s, self._clock = ttl_s, clock
        self._entry: tuple[tuple[str, str], float, ModelHealthResponse] | None = None

    def get(self, key: tuple[str, str]) -> ModelHealthResponse | None:
        if self._entry and self._entry[0] == key and self._clock() - self._entry[1] < self.ttl_s:
            return self._entry[2]
        return None

    def put(self, key: tuple[str, str], value: ModelHealthResponse) -> None:
        self._entry = (key, self._clock(), value)


def llm_dependency(settings: Settings = Depends(get_settings)) -> LLM:
    """The configured model client. Tests override this dependency with a fake."""
    return get_llm(settings)


def _unhealthy(provider: str, model: str, reachable: bool, message: str, checked_at: str) -> JSONResponse:
    body = ModelHealthResponse(provider=provider, model=model, reachable=reachable, checked_at=checked_at,
                               message=mask_secrets(message))
    return JSONResponse(status_code=503, content=body.model_dump())


@router.get("/model/health", response_model=ModelHealthResponse, responses={503: {"model": ModelHealthResponse}})
def model_health(request: Request, settings: Settings = Depends(get_settings)):
    cache: HealthCache = request.app.state.model_health_cache
    provider, model = settings.llm_provider, settings.llm_model or settings.llm_provider
    checked_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        factory = request.app.dependency_overrides.get(llm_dependency, llm_dependency)
        llm: LLM = factory(settings) if factory is llm_dependency else factory()
        provider, model = llm.provider, llm.model
        cached = cache.get((provider, model))
        if cached:
            return cached
        health = llm.health()
    except LLMError as exc:
        return _unhealthy(provider, model, False, str(exc), checked_at)
    if not health.reachable or health.model_available is False:
        return _unhealthy(provider, model, health.reachable, health.message, checked_at)
    ok = ModelHealthResponse(provider=provider, model=model, reachable=True, message=health.message, checked_at=checked_at)
    cache.put((provider, model), ok)
    return ok
