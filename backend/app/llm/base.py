"""The one interface every model provider implements. All model calls in the app go through it.

Errors follow the teammate backend's split (mizan/llm/base.py): the model cannot be reached vs. it answered badly.
"""

from typing import Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """Base class for model failures. Messages are meant to be shown to the user."""


class LLMUnavailable(LLMError):
    """The provider cannot be reached, is not configured, or failed in a way a retry will not fix."""


class BadOutput(LLMError):
    """The model answered, but not with JSON that validates against the requested schema."""


@runtime_checkable
class LLM(Protocol):
    name: str  # provider and model, e.g. "fake" or "groq:llama-3.3-70b"; recorded with every result

    def complete_json(self, system: str, user: str, schema: type[T]) -> T:
        """Ask for one JSON object matching `schema` and return it validated.

        Raises LLMUnavailable or BadOutput.
        """
        ...
