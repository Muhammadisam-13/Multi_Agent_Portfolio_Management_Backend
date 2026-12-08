"""Named model backends: Local, Claude and Codex. One debate (bull, bear, judge, claim support, the L2 reruns) uses one backend for every call.

`LLM_BACKEND` in backend/.env picks the default; empty keeps LLM_PROVIDER / LLM_MODEL exactly as before (nothing existing changes). A request can
pick another backend (`POST /debate` with `backend`). The backend only swaps provider and model: budgets, cache, retries and the faithfulness
layer are the same code for all three.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.core.config import Settings
from app.llm.cli_client import cli_available

BACKENDS = ("local", "claude", "codex")
LABELS = {"local": "Local model", "claude": "Claude", "codex": "Codex (OpenAI)"}
_KEY_ATTR = {"anthropic": ("anthropic_api_key", "ANTHROPIC_API_KEY"), "openai": ("openai_api_key", "OPENAI_API_KEY"),
             "groq": ("groq_api_key", "GROQ_API_KEY"), "gemini": ("gemini_api_key", "GEMINI_API_KEY"),
             "openrouter": ("openrouter_api_key", "OPENROUTER_API_KEY")}


class BackendInfo(BaseModel):
    id: str                  # local | claude | codex
    label: str
    provider: str            # the provider this backend uses (ollama, claude_cli, anthropic, codex_cli, openai, ...)
    model: str               # "" = the CLI's own default model
    auth: str                # "cli login", "api key" or "none"
    configured: bool         # everything this backend needs is set (a CLI is found on PATH, a key is present, a model is named)
    problem: str = ""        # why it is not configured, in words
    is_default: bool = False


def backend_provider_model(settings: Settings, backend: str) -> tuple[str, str]:
    if backend == "local":
        model = settings.local_llm_model.strip()
        if not model and settings.llm_provider == settings.local_llm_provider:
            model = settings.llm_model.strip()
        return settings.local_llm_provider, model
    if backend == "claude":
        return settings.claude_llm_provider, settings.claude_llm_model.strip()
    if backend == "codex":
        return settings.codex_llm_provider, settings.codex_llm_model.strip()
    raise ValueError(f"Unknown backend '{backend}'. Use one of: {', '.join(BACKENDS)}.")


def default_backend(settings: Settings) -> str:
    """The backend a request without `backend` uses: LLM_BACKEND, or "" (= LLM_PROVIDER as configured)."""
    return settings.llm_backend


def settings_for_backend(settings: Settings, backend: str | None, effort: str | None = None) -> Settings:
    """Settings whose LLM_PROVIDER / LLM_MODEL are the chosen backend's. None or "" = LLM_BACKEND, and when that is empty too, unchanged.

    `effort` (low, medium, high) is the Codex reasoning effort of this request; it only applies when the backend is the Codex CLI and wins over
    CODEX_REASONING_EFFORT. Claude and the local model have no such setting and ignore it."""
    backend = backend or settings.llm_backend
    if not backend:
        return settings
    provider, model = backend_provider_model(settings, backend)
    same = provider == settings.llm_provider and model == settings.llm_model.strip()
    update = {"llm_provider": provider, "llm_model": model, "llm_fallback_models": settings.llm_fallback_models if same else ""}
    if effort and provider == "codex_cli":
        update["codex_reasoning_effort"] = effort
    return settings.model_copy(update=update)


def describe_backends(settings: Settings) -> list[BackendInfo]:
    out = []
    for b in BACKENDS:
        provider, model = backend_provider_model(settings, b)
        problem, auth = "", "none"
        if provider in ("claude_cli", "codex_cli"):
            auth = "cli login"
            binary = settings.claude_cli_path if provider == "claude_cli" else settings.codex_cli_path
            if not cli_available(binary):
                problem = (f"'{binary}' is not on PATH. Install it and sign in "
                           f"({'claude, then /login' if provider == 'claude_cli' else 'codex login'}), or set "
                           f"{'CLAUDE_CLI_PATH' if provider == 'claude_cli' else 'CODEX_CLI_PATH'}.")
        else:
            if provider in _KEY_ATTR:
                auth = "api key"
                attr, env = _KEY_ATTR[provider]
                secret = getattr(settings, attr)
                if not (secret and secret.get_secret_value().strip()):
                    problem = f"{env} is empty in backend/.env."
            if not model and not problem:
                env = {"local": "LOCAL_LLM_MODEL", "claude": "CLAUDE_LLM_MODEL", "codex": "CODEX_LLM_MODEL"}[b]
                problem = f"{env} is empty."
        default = settings.llm_backend == b or (not settings.llm_backend and provider == settings.llm_provider
                                               and model == settings.llm_model.strip())
        out.append(BackendInfo(id=b, label=LABELS[b], provider=provider, model=model, auth=auth, configured=not problem,
                               problem=problem, is_default=default))
    return out
