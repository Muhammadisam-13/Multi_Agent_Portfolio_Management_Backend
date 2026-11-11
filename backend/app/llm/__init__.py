"""Language-model layer: one Protocol (base.LLM), providers chosen by LLM_PROVIDER in backend/.env."""

from app.core.config import Settings
from app.llm.base import LLM, BadOutput, LLMError, LLMUnavailable
from app.llm.fake import FakeLLM

__all__ = ["LLM", "BadOutput", "FakeLLM", "LLMError", "LLMUnavailable", "get_llm"]


def get_llm(settings: Settings) -> LLM:
    """The configured provider. Only 'fake' exists until Prompt 2 adds the real providers."""
    if settings.llm_provider == "fake":
        return FakeLLM(name="fake")
    raise LLMUnavailable(f"LLM provider '{settings.llm_provider}' is not implemented yet (arrives in Prompt 2). "
                         f"Set LLM_PROVIDER=fake in backend/.env for now.")
