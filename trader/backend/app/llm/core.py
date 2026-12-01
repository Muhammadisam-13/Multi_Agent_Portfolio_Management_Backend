"""Shared machinery for the HTTP providers: rate limiter, retry with backoff, JSON extraction, corrective retry.

The corrective retry (one re-ask that names the problem) is adapted from
Multi_Agent_Portfolio_Management_Backend/mizan/llm/ollama.py (chat, RETRY_PROMPT; commit ac2b73f). Pydantic validation
replaces mizan/llm/schema_check.py.
"""

import json
import logging
import re
import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from pydantic import BaseModel, ValidationError

from app.llm.base import LLMMeta, LLMResult, LLMUnavailable, T
from app.llm.budget import TokenLimiter, UsageStore, estimate_tokens, format_wait
from app.llm.errors import (AuthError, InvalidOutput, ModelNotFound, ProviderUnreachable, QuotaExhausted, RateLimited,
                            mask_secrets, model_not_found_message)

logger = logging.getLogger("app.llm")
MAX_TRIES = 3                 # per request, for 429 and 5xx
MAX_TPM_WAITS = 2             # a 429 on tokens PER MINUTE is waited out (the minute resets), at most this many times per request; it does not use up a try
TPM_WAIT_S = 65.0             # when the provider says no time: a whole minute and a little more; also the longest wait we accept for one (Prompt 7b)
BACKOFF_BASE_S = 1.0          # 1 s, then 2 s
MAX_WAIT_S = 30.0             # never block longer than this on one Retry-After; fail with RateLimited instead
THINK_BLOCK = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
RETRY_NOTE = ("\n\nYour previous reply could not be used: {problem}. Reply again with only a JSON object that matches "
              "the requested schema, and nothing else.")
SCHEMA_NOTE = "\n\nReply with only one JSON object that validates against this JSON schema, with no other text:\n{schema}"
_MODEL_ERROR = re.compile(r"model.{0,60}(not found|does not exist|not exist|is not a valid|not supported|decommission|"
                          r"unknown|invalid)|(unknown|invalid|no such) model|not a valid model|model (id|name)",
                          re.IGNORECASE | re.DOTALL)


class RateLimiter:
    """At most `rpm` requests in any 60 s window (sliding). rpm <= 0 means no limit. Free tiers are strict."""

    def __init__(self, rpm: int, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.rpm, self._clock, self._sleep = rpm, clock, sleep
        self._stamps: deque[float] = deque()
        self._lock = threading.Lock()

    def _expire(self, now: float) -> None:
        while self._stamps and now - self._stamps[0] >= 60:
            self._stamps.popleft()

    def acquire(self) -> None:
        if self.rpm <= 0:
            return
        with self._lock:
            now = self._clock()
            self._expire(now)
            if len(self._stamps) >= self.rpm:
                self._sleep(max(60 - (now - self._stamps[0]), 0))
                now = self._clock()
                self._expire(now)
            self._stamps.append(now)


_limiters: dict[str, RateLimiter] = {}


def get_limiter(provider: str, rpm: int) -> RateLimiter:
    """One limiter per provider for the whole process, so several clients of the same provider share the quota."""
    limiter = _limiters.get(provider)
    if limiter is None or limiter.rpm != rpm:
        limiter = _limiters[provider] = RateLimiter(rpm)
    return limiter


def extract_json(text: str) -> str:
    """The JSON object in a model reply: drops <think> blocks and code fences, then takes the outermost {...}."""
    text = THINK_BLOCK.sub("", text).strip()
    fenced = FENCE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else text


def validation_summary(exc: ValidationError, limit: int = 4) -> str:
    parts = []
    for err in exc.errors()[:limit]:
        where = ".".join(str(p) for p in err["loc"]) or "reply"
        parts.append("the reply is not valid JSON" if err["type"] == "json_invalid" else f"{where}: {err['msg']}")
    more = f" (+{exc.error_count() - limit} more)" if exc.error_count() > limit else ""
    return "; ".join(parts) + more


def server_message(resp: httpx.Response) -> str:
    """The provider's own error text from a JSON error body, or the start of the raw body."""
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200].strip()
    if isinstance(body, list) and body:
        body = body[0]
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            return str(err.get("message") or err.get("detail") or err)[:300]
        if isinstance(err, str):
            return err[:300]
        return str(body.get("message") or body.get("detail") or "")[:300]
    return str(body)[:200]


def is_model_error(message: str) -> bool:
    return bool(_MODEL_ERROR.search(message))


@dataclass(frozen=True)
class RawReply:
    text: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    truncated: bool = False       # the provider said it stopped at the token limit


def int_or_none(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _add(total: int | None, new: int | None) -> int | None:
    return total if new is None else (new if total is None else total + new)


_TPM = re.compile(r"tokens per minute|\bTPM\b", re.I)
_TRY_AGAIN = re.compile(r"try again in\s+(?:(\d+(?:\.\d+)?)\s*m(?!s)\s*)?(?:(\d+(?:\.\d+)?)\s*s)?", re.I)


def is_tpm_limit(resp: httpx.Response) -> bool:
    """A 429 about tokens per MINUTE (it resets within a minute), not per day or per request count."""
    return resp.status_code == 429 and bool(_TPM.search(server_message(resp)))


def tpm_wait_s(resp: httpx.Response) -> float | None:
    """How long to wait for a tokens-per-minute reset: Retry-After when the provider sends it, else the "try again in 6.5s" of its message plus a second, else
    65 s. None when the provider asks for longer than 65 s (that is not a per-minute reset: the normal path raises RateLimited)."""
    after = _retry_after(resp)
    if after is not None:
        return after if after <= TPM_WAIT_S else None
    m = _TRY_AGAIN.search(server_message(resp))
    if m and (m.group(1) or m.group(2)):
        seconds = float(m.group(1) or 0) * 60 + float(m.group(2) or 0)
        return min(seconds + 1.0, TPM_WAIT_S) if seconds <= TPM_WAIT_S else None
    return TPM_WAIT_S


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("retry-after")
    try:
        return max(float(value), 0.0) if value is not None else None
    except ValueError:
        return None


class StructuredClient(ABC):
    """Base for every real provider: one request path, one validation/retry loop."""

    key_env: str = ""             # name of the .env variable that holds the key, for messages

    def __init__(self, *, provider: str, model: str, api_key: str | None, temperature: float, timeout_s: float,
                 limiter: RateLimiter | None = None, http: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep, max_output_tokens: int = 1200,
                 token_limiter: TokenLimiter | None = None, usage: UsageStore | None = None, tpd: int = 0):
        self.provider, self.model, self.temperature, self.timeout_s = provider, model, temperature, timeout_s
        self.max_output_tokens = max_output_tokens
        self.token_limiter, self.usage, self.tpd = token_limiter, usage, tpd   # tpd <= 0 or no store: no daily limit
        self._api_key = api_key or ""
        self.limiter = limiter or RateLimiter(0)
        self.http = http or httpx.Client(timeout=timeout_s)
        self._sleep = sleep

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"

    def __repr__(self) -> str:                          # never includes the key
        return f"{type(self).__name__}(provider={self.provider!r}, model={self.model!r})"

    # --- the public interface ---------------------------------------------------------------
    def complete_json(self, system: str, user: str, schema: type[T]) -> T:
        return self.complete_json_with_meta(system, user, schema).parsed

    def complete_json_with_meta(self, system: str, user: str, schema: type[T]) -> LLMResult[T]:
        started = time.perf_counter()
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        problem = ""
        raws: list[str] = []
        for attempt in (1, 2):
            note = RETRY_NOTE.format(problem=problem) if attempt == 2 else ""
            reply = self._budgeted_call(system, user + note, schema)
            prompt_tokens = _add(prompt_tokens, reply.prompt_tokens)
            completion_tokens = _add(completion_tokens, reply.completion_tokens)
            raws.append(reply.text)
            try:
                parsed = schema.model_validate_json(extract_json(reply.text))
            except ValidationError as exc:
                problem = validation_summary(exc)
                if reply.truncated:
                    problem += " (the reply was cut off at the token limit)"
                continue
            meta = LLMMeta(self.provider, self.model, prompt_tokens, completion_tokens,
                           round((time.perf_counter() - started) * 1000, 1), attempt, raw_text=reply.text)
            return LLMResult(parsed, meta)
        raise InvalidOutput(f"Model '{self.model}' at {self.provider} did not return JSON matching {schema.__name__} "
                            f"after 2 attempts (last problem: {self._m(problem)}).", self.provider, [self._m(r) for r in raws],
                            prompt_tokens, completion_tokens, self.model)

    def _budgeted_call(self, system: str, user: str, schema: type[BaseModel]) -> RawReply:
        """One model answer inside the budgets: daily quota check, wait for the per-minute token budget, then record usage."""
        self._check_daily_quota()
        estimate = estimate_tokens(system, user, json.dumps(schema.model_json_schema()),
                                   max_output_tokens=self.max_output_tokens)
        reservation = self.token_limiter.acquire(estimate) if self.token_limiter else None
        reply = self._raw_call(system, user, schema)
        known = reply.prompt_tokens is not None and reply.completion_tokens is not None
        actual = reply.prompt_tokens + reply.completion_tokens if known else estimate   # no report: keep the estimate
        if self.token_limiter:
            self.token_limiter.correct(reservation, actual)
        if self.usage:
            self.usage.add(self.provider, self.model, actual)
        return reply

    def _check_daily_quota(self) -> None:
        if not self.usage or self.tpd <= 0:
            return
        used = self.usage.get(self.provider, self.model).tokens
        if used >= self.tpd:
            resets = self.usage.resets_at()
            raise QuotaExhausted(
                f"The daily token budget for {self.provider} model '{self.model}' is used up ({used:,} of {self.tpd:,} "
                f"tokens today, LLM_TPD). It resets at {resets:%H:%M} UTC (in about {format_wait(self.usage.time_to_reset())}). "
                f"Raise LLM_TPD, set LLM_FALLBACK_MODELS, or wait.", self.provider, self.model, resets.isoformat())

    # --- provider hooks -----------------------------------------------------------------------
    @abstractmethod
    def _raw_call(self, system: str, user: str, schema: type[BaseModel]) -> RawReply:
        """One model answer (HTTP retries for 429/5xx are done inside through self._send)."""

    @abstractmethod
    def _list_models(self) -> list[str]:
        """Model names the provider offers. May raise LLMUnavailable."""

    # --- helpers for the providers --------------------------------------------------------------
    def _m(self, text: str) -> str:
        return mask_secrets(text, self._api_key)

    def _send(self, make_request: Callable[[], httpx.Response]) -> httpx.Response:
        """Rate-limit, send, and retry on 429 and 5xx (max 3 tries, exponential backoff, Retry-After honoured). A 429 on tokens per MINUTE is waited out
        instead of failing (Retry-After, else the provider's "try again in", else 65 s; at most two such waits per request, they do not use up a try)."""
        attempt, tpm_waits = 0, 0
        while attempt < MAX_TRIES:
            attempt += 1
            self.limiter.acquire()
            try:
                resp = make_request()
            except httpx.TimeoutException as exc:
                raise ProviderUnreachable(self._m(f"{self.provider} did not answer within {self.timeout_s:g} s "
                                                  f"(raise LLM_TIMEOUT_S if the model is slow)."), self.provider) from exc
            except httpx.HTTPError as exc:
                raise ProviderUnreachable(self._m(f"{self.provider} could not be reached ({type(exc).__name__}). "
                                                  f"Check the network and the provider's base URL."), self.provider) from exc
            if resp.status_code != 429 and resp.status_code < 500:
                return resp
            if tpm_waits < MAX_TPM_WAITS and is_tpm_limit(resp):
                wait = tpm_wait_s(resp)
                if wait is not None:
                    tpm_waits += 1
                    attempt -= 1
                    logger.warning("%s hit its tokens-per-minute limit (HTTP 429: %s). Waiting %.0f s for the minute to reset (wait %d of %d), then asking again.",
                                   self.provider, self._m(server_message(resp)), wait, tpm_waits, MAX_TPM_WAITS)
                    self._sleep(wait)
                    continue
            retry_after = _retry_after(resp)
            last = attempt == MAX_TRIES
            if resp.status_code == 429 and (last or (retry_after or 0) > MAX_WAIT_S):
                wait = f" Try again in about {retry_after:g} s." if retry_after else ""
                raise RateLimited(self._m(f"{self.provider} is rate-limiting requests (HTTP 429): "
                                          f"{server_message(resp)}.{wait} Lower LLM_RPM or wait."), self.provider, retry_after)
            if last:
                raise ProviderUnreachable(self._m(f"{self.provider} failed with HTTP {resp.status_code} after {MAX_TRIES} "
                                                  f"tries: {server_message(resp)}"), self.provider)
            self._sleep(retry_after if retry_after is not None else BACKOFF_BASE_S * 2 ** (attempt - 1))
        raise AssertionError("unreachable")

    def _raise_for(self, resp: httpx.Response, message: str | None = None) -> None:
        """Turn a non-2xx answer into the right typed error. Does nothing for 2xx."""
        if resp.is_success:
            return
        said = self._m(message if message is not None else server_message(resp))
        code = resp.status_code
        if code in (401, 403):
            env = f" Check {self.key_env} in backend/.env." if self.key_env else ""
            raise AuthError(f"{self.provider} rejected the API key (HTTP {code}).{env} The server said: {said}", self.provider)
        if code == 404 or (code in (400, 422) and is_model_error(said)):
            raise self._model_not_found(said)
        raise LLMUnavailable(f"{self.provider} answered HTTP {code}: {said}")

    def _model_not_found(self, said: str = "") -> ModelNotFound:
        try:
            available = self._list_models()
        except Exception:                                # the list is a courtesy; never hide the real problem behind it
            available = []
        return ModelNotFound(model_not_found_message(self.provider, self.model, available, server_said=said),
                             self.provider, available)

    def _json_body(self, resp: httpx.Response) -> dict:
        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMUnavailable(f"{self.provider} sent something that is not JSON (HTTP {resp.status_code}).") from exc
        if not isinstance(data, dict):
            raise LLMUnavailable(f"{self.provider} sent an unexpected answer shape.")
        return data
