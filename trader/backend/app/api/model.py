"""GET /model/health: which model is configured and whether the provider answers. No secrets. Cached 30 s when healthy; usage is always fresh."""

import time
from collections.abc import Callable

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.llm import LLM, LLMError, get_llm
from app.llm.backends import BackendInfo, describe_backends, settings_for_backend
from app.llm.budget import get_usage_store, usage_path
from app.llm.errors import mask_secrets

router = APIRouter(tags=["health"])
TTL_S = 30.0


class UsageInfo(BaseModel):
    """Today's use of the active model (UTC day, from data/cache/llm_usage.json) and the configured limits."""

    date: str
    used_tokens: int
    used_requests: int         # model answers asked for today (a corrective re-ask counts as one more)
    tokens_per_day_limit: int  # LLM_TPD (0 = off)
    tokens_per_minute_limit: int   # LLM_TPM (0 = off)
    requests_per_minute_limit: int  # LLM_RPM (0 = off)
    max_output_tokens: int
    resets_at: str             # when the daily count starts again (UTC)
    fallback_models: list[str]


class ModelHealthResponse(BaseModel):
    provider: str
    model: str
    reachable: bool
    message: str
    checked_at: str            # UTC time of the real check (a cached answer keeps the time it was checked)
    usage: UsageInfo | None = None


def usage_info(settings: Settings, provider: str, model: str) -> UsageInfo:
    store = get_usage_store(usage_path(settings.data_dir))
    used = store.get(provider, model)
    return UsageInfo(date=store.today(), used_tokens=used.tokens, used_requests=used.requests,
                     tokens_per_day_limit=settings.llm_tpd, tokens_per_minute_limit=settings.llm_tpm,
                     requests_per_minute_limit=settings.llm_rpm, max_output_tokens=settings.llm_max_output_tokens,
                     resets_at=store.resets_at().isoformat(), fallback_models=settings.fallback_models)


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
    """The configured model client (LLM_BACKEND when set). Tests override this dependency with a fake."""
    return get_llm(settings_for_backend(settings, None))


def _unhealthy(settings: Settings, provider: str, model: str, reachable: bool, message: str,
               checked_at: str) -> JSONResponse:
    body = ModelHealthResponse(provider=provider, model=model, reachable=reachable, checked_at=checked_at,
                               message=mask_secrets(message), usage=usage_info(settings, provider, model))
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
        if cached:                                       # the health is cached, the usage numbers never are
            return cached.model_copy(update={"usage": usage_info(settings, provider, model)})
        health = llm.health()
    except LLMError as exc:
        return _unhealthy(settings, provider, model, False, str(exc), checked_at)
    if not health.reachable or health.model_available is False:
        return _unhealthy(settings, provider, model, health.reachable, health.message, checked_at)
    ok = ModelHealthResponse(provider=provider, model=model, reachable=True, message=health.message, checked_at=checked_at)
    cache.put((provider, model), ok)
    return ok.model_copy(update={"usage": usage_info(settings, provider, model)})


class BackendsResponse(BaseModel):
    default: str               # LLM_BACKEND, or "" when LLM_PROVIDER / LLM_MODEL are used as configured
    default_provider: str      # what a request without `backend` uses
    default_model: str
    backends: list[BackendInfo]
    note: str = ("A backend is chosen per debate with `backend` in POST /debate (and POST /suggest). Every model call of that debate (bull, bear, judge, "
                 "claim support, the L2 reruns) uses it. 'configured' checks the settings and that a CLI is on PATH; a CLI's sign-in is checked on the first call.")


@router.get("/model/backends", response_model=BackendsResponse)
def model_backends(settings: Settings = Depends(get_settings)) -> BackendsResponse:
    chosen = settings_for_backend(settings, None)
    return BackendsResponse(default=settings.llm_backend, default_provider=chosen.llm_provider, default_model=chosen.llm_model,
                            backends=describe_backends(settings))
