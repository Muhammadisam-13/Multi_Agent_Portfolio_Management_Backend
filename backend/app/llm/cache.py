"""Response cache for development: repeated runs cost nothing. Switch with LLM_CACHE=true|false.

Key: sha256 of (provider, model, system, user, schema name, schema JSON, temperature). The schema JSON is included on top of
the name so editing a schema never returns an answer shaped for the old one. Only successful, validated answers are written;
failures are never cached. Files live under data/cache/llm/ (git-ignored).
"""

import hashlib
import json
import os
import time
from dataclasses import asdict
from pathlib import Path

from pydantic import ValidationError

from app.llm.base import LLM, LLMMeta, LLMResult, ProviderHealth, T


def cache_key(provider: str, model: str, system: str, user: str, schema: type, temperature: float) -> str:
    schema_json = json.dumps(schema.model_json_schema(), sort_keys=True)
    payload = json.dumps([provider, model, system, user, schema.__name__, schema_json, temperature])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class CachingLLM:
    """Wraps a real client: same interface, answers from disk when the same request was already answered."""

    def __init__(self, inner: LLM, directory: Path, temperature: float):
        self.inner, self.directory, self.temperature = inner, Path(directory), temperature
        self.hits = 0
        self.misses = 0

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
        started = time.perf_counter()
        path = self.directory / f"{cache_key(self.provider, self.model, system, user, schema, self.temperature)}.json"
        hit = self._read(path, schema, started)
        if hit is not None:
            self.hits += 1
            return hit
        self.misses += 1
        result = self.inner.complete_json_with_meta(system, user, schema)      # a failure raises here and is not stored
        self._write(path, result)
        return result

    def _read(self, path: Path, schema: type[T], started: float) -> LLMResult[T] | None:
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            parsed = schema.model_validate(stored["parsed"])
            meta = stored["meta"]
        except (OSError, ValueError, KeyError, ValidationError):
            return None                                  # missing, unreadable or stale: treat as a miss
        return LLMResult(parsed, LLMMeta(meta["provider"], meta["model"], meta.get("prompt_tokens"),
                                         meta.get("completion_tokens"), round((time.perf_counter() - started) * 1000, 1),
                                         meta.get("attempts", 1), cached=True,
                                         fallback_from=tuple(meta.get("fallback_from", ())), raw_text=meta.get("raw_text", "")))

    def _write(self, path: Path, result: LLMResult) -> None:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"parsed": result.parsed.model_dump(mode="json"), "meta": asdict(result.meta)}),
                           encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass                                         # a cache that cannot be written must never break a real answer
