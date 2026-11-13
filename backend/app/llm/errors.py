"""Typed model errors with messages the UI can show as they are. Secrets are masked in every message.

All are LLMUnavailable (cannot use the provider right now) except InvalidOutput, which is BadOutput (the model answered,
but not with valid JSON, even after the corrective retry).
"""

import re

from app.llm.base import BadOutput, LLMUnavailable

# Backstop patterns for keys that a provider may echo back in an error body (full or partly starred).
_KEY_PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9*_\-]{6,}"),          # Groq
    re.compile(r"AIza[0-9A-Za-z*_\-]{12,}"),         # Google (Gemini)
    re.compile(r"sk-[A-Za-z0-9*_\-]{6,}"),           # OpenAI-style, OpenRouter (sk-or-...), Anthropic (sk-ant-...)
    re.compile(r"(?i)(bearer|x-api-key:?|api[_-]?key[=:]?)\s+[^\s\"',]{6,}"),
]
MASK = "***"
_MIN_SECRET_LEN = 6


def mask_secrets(text: str, *secrets: str | None) -> str:
    """Replace every given secret and anything shaped like an API key with ***."""
    for secret in secrets:
        if secret and len(secret) >= _MIN_SECRET_LEN:
            text = text.replace(secret, MASK)
    for pattern in _KEY_PATTERNS:
        text = pattern.sub(MASK, text)
    return text


class ProviderUnreachable(LLMUnavailable):
    """Network failure, timeout, or a 5xx that persisted after the retries."""

    code = "provider_unreachable"

    def __init__(self, message: str, provider: str = ""):
        super().__init__(mask_secrets(message))
        self.provider = provider


class AuthError(LLMUnavailable):
    """The key is missing or the provider rejected it (HTTP 401/403)."""

    code = "auth_error"

    def __init__(self, message: str, provider: str = ""):
        super().__init__(mask_secrets(message))
        self.provider = provider


class RateLimited(LLMUnavailable):
    """HTTP 429 that persisted after the retries (or asked for a wait longer than we are willing to block)."""

    code = "rate_limited"

    def __init__(self, message: str, provider: str = "", retry_after_s: float | None = None):
        super().__init__(mask_secrets(message))
        self.provider = provider
        self.retry_after_s = retry_after_s


class QuotaExhausted(LLMUnavailable):
    """The daily token budget (LLM_TPD) of a model is used up. Says which model and when the count starts again."""

    code = "quota_exhausted"

    def __init__(self, message: str, provider: str = "", model: str = "", resets_at: str = ""):
        super().__init__(mask_secrets(message))
        self.provider = provider
        self.model = model
        self.resets_at = resets_at


class ModelNotFound(LLMUnavailable):
    """The configured LLM_MODEL does not exist at the provider. `available` lists what the provider offers (may be empty)."""

    code = "model_not_found"

    def __init__(self, message: str, provider: str = "", available: list[str] | None = None):
        super().__init__(mask_secrets(message))
        self.provider = provider
        self.available = available or []


class InvalidOutput(BadOutput):
    """No schema-valid JSON after the first answer and one corrective retry."""

    code = "invalid_output"

    def __init__(self, message: str, provider: str = "", raw_outputs: list[str] | None = None, prompt_tokens: int | None = None,
                 completion_tokens: int | None = None, model: str = ""):
        super().__init__(mask_secrets(message))
        self.provider = provider
        self.prompt_tokens, self.completion_tokens = prompt_tokens, completion_tokens      # what the failed answers cost, as the provider reported it
        self.model = model                                                                  # the model that wrote them (a fallback model, not always the first one)
        self.raw_outputs = [mask_secrets(r) for r in (raw_outputs or [])]      # the text of every rejected answer, oldest first


def model_not_found_message(provider: str, model: str, available: list[str], limit: int = 40,
                            server_said: str = "") -> str:
    head = f"Model '{model}' is not available at {provider} (check LLM_MODEL in backend/.env)."
    if server_said:
        head += f" The server said: {server_said}"
    if model.removeprefix("models/") in available:
        return head + " It appears in the provider's list but was refused, so pick a newer model from that list."
    if not available:
        return head + " The provider's model list could not be fetched; check its documentation for current names."
    shown = sorted(available)[:limit]
    more = f" ... and {len(available) - limit} more" if len(available) > limit else ""
    return f"{head} Available models: {', '.join(shown)}{more}."
