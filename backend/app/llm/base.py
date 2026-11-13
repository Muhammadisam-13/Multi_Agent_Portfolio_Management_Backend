"""The one interface every model provider implements. All model calls in the app go through it.

Errors follow the teammate backend's split (mizan/llm/base.py): the model cannot be reached vs. it answered badly.
The specific, UI-readable subclasses (AuthError, RateLimited, ...) live in app/llm/errors.py.
"""

from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """Base class for model failures. Messages are meant to be shown to the user."""


class LLMUnavailable(LLMError):
    """The provider cannot be reached, is not configured, or failed in a way a retry will not fix."""


class BadOutput(LLMError):
    """The model answered, but not with JSON that validates against the requested schema."""


@dataclass(frozen=True)
class LLMMeta:
    """What a call cost and how it went. Recorded next to every result (rule 4: every model call is traceable)."""

    provider: str
    model: str
    prompt_tokens: int | None      # None when the provider did not report it
    completion_tokens: int | None
    latency_ms: float              # wall-clock time of the call, retries included (a cache hit reports its own tiny time)
    attempts: int                  # model answers asked for: 1, or 2 when the first was invalid and was re-asked
    cached: bool = False           # True when the answer came from data/cache/llm instead of the provider
    fallback_from: tuple[str, ...] = ()   # models of the same provider that were tried first and failed (model = who answered)
    raw_text: str = ""             # the text of the accepted answer as the model wrote it (what was parsed), so a run can store it


@dataclass(frozen=True)
class LLMResult(Generic[T]):
    parsed: T
    meta: LLMMeta


@dataclass(frozen=True)
class ProviderHealth:
    provider: str
    model: str
    reachable: bool
    model_available: bool | None   # None when the provider cannot say
    message: str                   # readable, never contains a secret


@runtime_checkable
class LLM(Protocol):
    name: str      # provider and model, e.g. "fake" or "groq:llama-3.3-70b"; recorded with every result
    provider: str  # "fake", "groq", "gemini", "openrouter", "anthropic" or "ollama"
    model: str

    def complete_json(self, system: str, user: str, schema: type[T]) -> T:
        """Ask for one JSON object matching `schema` and return it validated.

        Raises LLMUnavailable (or a subclass from app.llm.errors) or BadOutput (InvalidOutput).
        """
        ...

    def complete_json_with_meta(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        """Same call, returning the object together with provider, model, tokens, latency and attempts."""
        ...

    def health(self) -> ProviderHealth:
        """A cheap reachability check (no generation). Raises LLMUnavailable when the provider cannot be reached."""
        ...
