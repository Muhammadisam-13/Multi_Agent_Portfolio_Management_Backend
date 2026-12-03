"""Model fallback inside one provider: when a model's daily quota is used up, it keeps rate-limiting after the retries, or it
does not exist, the next model of the LLM_FALLBACK_MODELS list is tried. Never across providers (the constructor refuses).

The model that answered is in `meta.model`; the models that failed first are in `meta.fallback_from`. Every switch is logged
as a warning, so a different model is never used without a trace.
"""

import logging
from dataclasses import replace

from app.llm.base import LLM, LLMResult, LLMUnavailable, ProviderHealth, T
from app.llm.errors import ModelNotFound, QuotaExhausted, RateLimited

logger = logging.getLogger("app.llm")
FALLBACK_ERRORS = (QuotaExhausted, RateLimited, ModelNotFound)


class FallbackLLM:
    def __init__(self, clients: list[LLM]):
        if not clients:
            raise ValueError("FallbackLLM needs at least one model.")
        providers = {c.provider for c in clients}
        if len(providers) != 1:
            raise ValueError(f"Fallback models must belong to one provider, got {sorted(providers)}. "
                             f"The app never falls back silently across providers.")
        models = [c.model for c in clients]
        if len(set(models)) != len(models):
            raise ValueError(f"Fallback list repeats a model: {models}")
        self.clients = list(clients)

    @property
    def name(self) -> str:
        return self.clients[0].name

    @property
    def provider(self) -> str:
        return self.clients[0].provider

    @property
    def model(self) -> str:
        return self.clients[0].model

    def health(self) -> ProviderHealth:
        return self.clients[0].health()              # the active (first) model; the others are only used on failure

    def complete_json(self, system: str, user: str, schema: type[T]) -> T:
        return self.complete_json_with_meta(system, user, schema).parsed

    def complete_json_with_meta(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        failed: list[tuple[str, LLMUnavailable]] = []
        for index, client in enumerate(self.clients):
            try:
                result = client.complete_json_with_meta(system, user, schema)
            except FALLBACK_ERRORS as exc:
                failed.append((client.model, exc))
                if index + 1 < len(self.clients):
                    logger.warning("Model %s failed (%s: %s) - trying %s next.", client.name, type(exc).__name__, exc,
                                   self.clients[index + 1].name)
                continue
            if failed:
                result = LLMResult(result.parsed, replace(result.meta, fallback_from=tuple(m for m, _ in failed)))
            return result
        last = failed[-1][1]
        if len(failed) == 1:
            raise last
        summary = " | ".join(f"{model}: {exc}" for model, exc in failed)
        raise type(last)(f"Every model of {self.provider} failed. {summary}", self.provider)
