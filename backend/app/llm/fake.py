"""A scripted stand-in model for tests: no network, no keys. Idea from mizan/llm/fake.py, rewritten for complete_json."""

import json
import time
from typing import Any

from pydantic import BaseModel, ValidationError

from app.llm.base import BadOutput, LLMMeta, LLMResult, ProviderHealth, T


class FakeLLM:
    """Returns scripted responses in order, one per complete_json call.

    Each response may be:
      - a BaseModel instance: returned as is (it must be an instance of the requested schema);
      - a dict or a JSON string: validated against the requested schema, BadOutput if it does not match;
      - an Exception instance: raised (to test error paths);
      - a callable(system, user, schema): called with the prompt, and its result handled as one of the above (Prompt 7b).
    With responses=None every call raises, so a test never gets an answer it did not script.
    Every call is recorded in `calls` as (system, user, schema).
    """

    def __init__(self, responses: list[BaseModel | dict | str | Exception] | None = None, name: str = "fake"):
        self.name = name
        self.provider = "fake"
        self.model = name
        self._responses: list[Any] = list(responses) if responses is not None else []
        self.calls: list[tuple[str, str, type[BaseModel]]] = []
        self.last_raw = ""          # the text of the last scripted answer (a string as scripted, anything else as JSON)

    @property
    def remaining(self) -> int:
        return len(self._responses)

    def complete_json(self, system: str, user: str, schema: type[T]) -> T:
        self.calls.append((system, user, schema))
        if not self._responses:
            raise AssertionError(f"FakeLLM has no scripted response left (call {len(self.calls)}, schema {schema.__name__})")
        reply = self._responses.pop(0)
        if callable(reply) and not isinstance(reply, (BaseModel, Exception)):
            reply = reply(system, user, schema)                 # a scripted answer that depends on the prompt (the faithfulness tests quote the evidence they are shown)
        if isinstance(reply, Exception):
            raise reply
        self.last_raw = reply if isinstance(reply, str) else (reply.model_dump_json() if isinstance(reply, BaseModel) else json.dumps(reply))
        if isinstance(reply, BaseModel):
            if not isinstance(reply, schema):
                raise BadOutput(f"scripted {type(reply).__name__} does not match requested schema {schema.__name__}")
            return reply
        try:
            if isinstance(reply, str):
                return schema.model_validate_json(reply)
            if isinstance(reply, dict):
                return schema.model_validate(reply)
        except ValidationError as exc:
            raise BadOutput(f"reply does not match {schema.__name__}: {exc.error_count()} error(s)") from exc
        raise TypeError(f"unsupported scripted response type: {type(reply).__name__}")

    def complete_json_with_meta(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        started = time.perf_counter()
        parsed = self.complete_json(system, user, schema)
        meta = LLMMeta("fake", self.model, 0, 0, round((time.perf_counter() - started) * 1000, 3), 1, raw_text=self.last_raw)
        return LLMResult(parsed, meta)

    def health(self) -> ProviderHealth:
        return ProviderHealth("fake", self.model, True, True, "fake provider (no network)")

    def __repr__(self) -> str:
        return f"FakeLLM(name={self.name!r}, remaining={self.remaining}, calls={len(self.calls)})"


def dumps(obj: dict) -> str:
    """JSON text for a scripted string response."""
    return json.dumps(obj)
