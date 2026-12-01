"""Fault injection for tests: FlakyLLM wraps another LLM (usually FakeLLM) and misbehaves on purpose, with no network.

Faults are used up in this order, one per call: `timeout_times` timeouts, then `fail_times` errors, then (if
`invalid_json_once`) one call that succeeds only after a corrective retry (meta.attempts == 2, as if the first reply had been
invalid JSON). After that it passes calls straight through to the inner LLM. Faulted calls do not reach the inner LLM.
"""

from dataclasses import replace

from app.llm.base import LLM, LLMError, LLMResult, ProviderHealth, T
from app.llm.errors import ProviderUnreachable


class FlakyLLM:
    def __init__(self, inner: LLM, *, fail_times: int = 0, error: LLMError | None = None, invalid_json_once: bool = False,
                 timeout_times: int = 0):
        self.inner = inner
        self.error = error or ProviderUnreachable("injected failure", inner.provider)
        self._timeouts, self._fails, self._invalid_once = timeout_times, fail_times, invalid_json_once
        self.calls = 0

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def provider(self) -> str:
        return self.inner.provider

    @property
    def model(self) -> str:
        return self.inner.model

    def health(self) -> ProviderHealth:
        return self.inner.health()

    def complete_json(self, system: str, user: str, schema: type[T]) -> T:
        return self.complete_json_with_meta(system, user, schema).parsed

    def complete_json_with_meta(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        self.calls += 1
        if self._timeouts > 0:
            self._timeouts -= 1
            raise ProviderUnreachable(f"{self.provider} did not answer within the timeout (injected).", self.provider)
        if self._fails > 0:
            self._fails -= 1
            raise self.error
        result = self.inner.complete_json_with_meta(system, user, schema)
        if self._invalid_once:
            self._invalid_once = False
            return LLMResult(result.parsed, replace(result.meta, attempts=2))
        return result
