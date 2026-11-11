"""Language-model layer: one Protocol (base.LLM), providers chosen by LLM_PROVIDER and LLM_MODEL in backend/.env."""

import httpx

from app.core.config import Settings
from app.llm.anthropic_client import AnthropicClient
from app.llm.base import LLM, BadOutput, LLMError, LLMMeta, LLMResult, LLMUnavailable, ProviderHealth
from app.llm.cache import CachingLLM
from app.llm.core import get_limiter
from app.llm.errors import AuthError, InvalidOutput, ModelNotFound, ProviderUnreachable, RateLimited, mask_secrets
from app.llm.fake import FakeLLM
from app.llm.ollama import OllamaClient
from app.llm.openai_compat import OpenAICompatClient

__all__ = ["LLM", "AuthError", "BadOutput", "FakeLLM", "InvalidOutput", "LLMError", "LLMMeta", "LLMResult",
           "LLMUnavailable", "ModelNotFound", "ProviderHealth", "ProviderUnreachable", "RateLimited", "get_llm",
           "mask_secrets"]

PROVIDERS = ("fake", "groq", "gemini", "openrouter", "anthropic", "ollama")
_KEYS = {"groq": ("groq_api_key", "GROQ_API_KEY"), "gemini": ("gemini_api_key", "GEMINI_API_KEY"),
         "openrouter": ("openrouter_api_key", "OPENROUTER_API_KEY"), "anthropic": ("anthropic_api_key", "ANTHROPIC_API_KEY")}


def get_llm(settings: Settings, *, http: httpx.Client | None = None, use_cache: bool | None = None,
            require_model: bool = True) -> LLM:
    """The configured provider. `http` lets tests inject a mocked transport; `use_cache` overrides LLM_CACHE;
    `require_model=False` lets the self-test list models before LLM_MODEL is chosen.

    Raises LLMUnavailable (AuthError for a missing key) with a message that says what to set in backend/.env.
    """
    provider = settings.llm_provider
    if provider not in PROVIDERS:
        raise LLMUnavailable(f"Unknown LLM_PROVIDER '{provider}'. Use one of: {', '.join(PROVIDERS)}.")
    if provider == "fake":
        return FakeLLM(name="fake")

    model = settings.llm_model.strip()
    if not model and require_model:
        raise LLMUnavailable(f"LLM_MODEL is empty. Set the model name for {provider} in backend/.env "
                             f"(run `python -m app.llm.selftest --list-models` from backend/ to see the names).")
    common = dict(model=model, temperature=settings.llm_temperature, timeout_s=settings.llm_timeout_s, http=http)
    if provider == "ollama":
        client: LLM = OllamaClient(base_url=settings.ollama_url, **common)
    else:
        attr, env = _KEYS[provider]
        secret = getattr(settings, attr)
        key = secret.get_secret_value().strip() if secret else ""
        if not key:
            raise AuthError(f"{env} is empty. Add it to backend/.env (never commit it).", provider)
        limiter = get_limiter(provider, settings.llm_rpm)
        if provider == "anthropic":
            client = AnthropicClient(api_key=key, limiter=limiter, **common)
        else:
            client = OpenAICompatClient(provider=provider, api_key=key, limiter=limiter, **common)

    cache = settings.llm_cache if use_cache is None else use_cache
    if cache:
        return CachingLLM(client, settings.data_dir / "cache" / "llm", settings.llm_temperature)
    return client
