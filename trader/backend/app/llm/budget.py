"""Token budgets for free tiers, which limit tokens as well as requests.

TokenLimiter: at most `tpm` tokens in any 60 s window (sliding). The tokens of a call are estimated before it (prompt length
plus the maximum output) and corrected with the provider's real usage after it. When the budget is used up it waits, with a
readable log line, instead of failing.

UsageStore: tokens and requests used today per provider and model, kept in data/cache/llm_usage.json so a restart does not
forget them. "Today" is the UTC day (a client-side approximation: providers reset on their own clock).
"""

import json
import logging
import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

logger = logging.getLogger("app.llm")
CHARS_PER_TOKEN = 4          # rough, for English and JSON; the real usage corrects it after each call


def estimate_tokens(*texts: str, max_output_tokens: int = 0) -> int:
    """Tokens a call is expected to use: input characters / 4 (rounded up) plus the largest answer allowed."""
    return math.ceil(sum(len(t) for t in texts) / CHARS_PER_TOKEN) + max_output_tokens


class TokenLimiter:
    """At most `tpm` tokens in any 60 s window. tpm <= 0 means no limit."""

    def __init__(self, tpm: int, name: str = "", clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.tpm, self.name, self._clock, self._sleep = tpm, name, clock, sleep
        self._entries: deque[list[float]] = deque()      # [timestamp, tokens], oldest first
        self._lock = threading.Lock()

    def _expire(self, now: float) -> None:
        while self._entries and now - self._entries[0][0] >= 60:
            self._entries.popleft()

    def used(self) -> int:
        with self._lock:
            self._expire(self._clock())
            return int(sum(e[1] for e in self._entries))

    def acquire(self, estimate: int) -> list[float] | None:
        """Reserve `estimate` tokens, waiting until the last 60 s leave room. Returns the reservation for `correct`."""
        if self.tpm <= 0:
            return None
        estimate = min(max(int(estimate), 0), self.tpm)   # a call bigger than the whole budget goes when the window is empty
        with self._lock:
            while True:
                now = self._clock()
                self._expire(now)
                used = int(sum(e[1] for e in self._entries))
                if used + estimate <= self.tpm:
                    break
                wait = max(60 - (now - self._entries[0][0]), 0.0)
                logger.info("Token budget for %s is used up (%s of %s tokens in the last minute, this call needs about %s): "
                            "waiting %.1f s.", self.name or "the model", f"{used:,}", f"{self.tpm:,}", f"{estimate:,}", wait)
                self._sleep(wait)
            entry = [now, float(estimate)]
            self._entries.append(entry)
            return entry

    def correct(self, reservation: list[float] | None, actual_tokens: int) -> None:
        """Replace the estimate of a finished call by what the provider reported."""
        if reservation is not None:
            reservation[1] = float(max(int(actual_tokens), 0))


_token_limiters: dict[tuple[str, str], TokenLimiter] = {}


def get_token_limiter(provider: str, model: str, tpm: int) -> TokenLimiter:
    """One limiter per provider and model for the whole process (each model has its own quota)."""
    limiter = _token_limiters.get((provider, model))
    if limiter is None or limiter.tpm != tpm:
        limiter = _token_limiters[(provider, model)] = TokenLimiter(tpm, f"{provider}:{model}")
    return limiter


@dataclass(frozen=True)
class Usage:
    tokens: int = 0
    requests: int = 0


class UsageStore:
    """Per provider and model: tokens and requests used today (UTC). A new day starts from zero."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path, self._clock = Path(path), clock
        self._lock = threading.Lock()

    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)

    def today(self) -> str:
        return self._now().date().isoformat()

    def resets_at(self) -> datetime:
        now = self._now()
        return datetime(now.year, now.month, now.day, tzinfo=UTC) + timedelta(days=1)

    def time_to_reset(self) -> timedelta:
        return self.resets_at() - self._now()

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("date") == self.today() and isinstance(data.get("usage"), dict):
                return data
        except (OSError, ValueError, AttributeError):
            pass
        return {"date": self.today(), "usage": {}}

    def get(self, provider: str, model: str) -> Usage:
        with self._lock:
            row = self._load()["usage"].get(f"{provider}:{model}") or {}
        return Usage(int(row.get("tokens", 0)), int(row.get("requests", 0)))

    def add(self, provider: str, model: str, tokens: int, requests: int = 1) -> None:
        with self._lock:
            data = self._load()
            row = data["usage"].setdefault(f"{provider}:{model}", {"tokens": 0, "requests": 0})
            row["tokens"] = int(row.get("tokens", 0)) + max(int(tokens), 0)
            row["requests"] = int(row.get("requests", 0)) + requests
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError as exc:                       # a counter that cannot be saved must never break an answer
                logger.warning("Could not save the daily LLM usage to %s: %s", self.path, exc)


_stores: dict[Path, UsageStore] = {}


def get_usage_store(path: Path) -> UsageStore:
    path = Path(path)
    if path not in _stores:
        _stores[path] = UsageStore(path)
    return _stores[path]


def usage_path(data_dir: Path) -> Path:
    return Path(data_dir) / "cache" / "llm_usage.json"


def format_wait(delta: timedelta) -> str:
    minutes = max(int(delta.total_seconds() // 60), 0)
    return f"{minutes // 60} h {minutes % 60} m"
