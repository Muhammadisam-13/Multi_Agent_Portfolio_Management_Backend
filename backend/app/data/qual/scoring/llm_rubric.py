"""Scorer (c): an LLM rubric through app/llm (Prompt 4b). Only unclassified announcements and news headlines are sent.

Rules:
  - one fixed rubric prompt (RUBRIC_VERSION); the model answers a strict JSON schema; temperature 0.2 (set by the caller's settings);
  - items go in batches; every answer is cached PER ITEM (data/cache/qual_scores/llm/), so a changed batch never re-asks an item;
  - a hard per-run budget of calls and tokens is checked BEFORE every call with the same estimate as the token limiter
    (characters / 4 + the largest answer allowed); when the next call would exceed it, nothing more is sent and the remaining
    items say why. A provider quota or availability error also stops the run. The FakeLLM reports 0 tokens, so after a call the
    budget counts the real usage or, when none is reported, the estimate;
  - the answer's `quote` must be found in the text we sent (after normalising case and spaces); otherwise the answer is rejected
    (the item has no LLM score and is flagged). Ids we did not send are ignored.
"""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from app.data.qual.scoring.events import EVENT_TYPES, EventType
from app.llm.base import LLM, BadOutput, LLMError
from app.llm.budget import estimate_tokens

RUBRIC_VERSION = "rubric-v1-2026-11-12"

SYSTEM = f"""You score short public news headlines and stock-exchange announcement titles about Pakistan Stock Exchange (PSX) companies.
Rubric {RUBRIC_VERSION}. For EACH input item return one object with:
- id: the item's id, unchanged.
- event_type: one of {", ".join(EVENT_TYPES)}.
- direction: from -1 (clearly bad for the named company's share price; for MARKET items, for Pakistani stocks in general) to +1 (clearly good); 0 if neutral or unclear.
- magnitude: 1 small/routine, 2 material, 3 major.
- relevance: 0 to 1, how much the text is about the named company itself (MARKET items: about the Pakistani stock market or economy).
- uncertainty: 0 to 1, how hedged, rumoured, disputed or vague the text is.
- quote: an exact, contiguous copy of the words in the text that support your answer (at most 200 characters, copied character for character).
- reason: one sentence that explains the score and repeats the quote in double quotes.
Use only the text given. Do not use anything you may know about later events, prices or outcomes. Public information only.
Return JSON: {{"items": [ ... ]}} with one object per input item."""


class RubricOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    event_type: EventType
    direction: float = Field(ge=-1, le=1)
    magnitude: int = Field(ge=1, le=3)
    relevance: float = Field(ge=0, le=1)
    uncertainty: float = Field(ge=0, le=1)
    quote: str = Field(max_length=200)
    reason: str = Field(max_length=400)


class RubricBatch(BaseModel):
    items: list[RubricOut]


@dataclass(frozen=True)
class RubricInput:
    key: str            # our item id (cache key part); the model sees a short local id instead
    ticker: str         # symbol, or MACRO
    company: str        # company name, or "the Pakistani stock market"
    text: str           # exactly what the model sees (headline + stored snippet, or the PSX title)


@dataclass
class LLMBudget:
    max_calls: int
    max_tokens: int
    calls: int = 0
    tokens: int = 0
    stopped: str | None = None

    def allows(self, estimate: int) -> bool:
        if self.stopped:
            return False
        if self.calls >= self.max_calls:
            self.stopped = f"call budget used ({self.calls} of {self.max_calls} calls this run)"
            return False
        if self.tokens + estimate > self.max_tokens:
            self.stopped = f"token budget: next call needs about {estimate} tokens, {self.tokens} of {self.max_tokens} used this run"
            return False
        return True


@dataclass
class RubricRun:
    scores: dict[str, RubricOut] = field(default_factory=dict)        # item key -> accepted answer
    rejected: dict[str, str] = field(default_factory=dict)            # item key -> fixed code: why there is no LLM score
    detail: dict[str, str] = field(default_factory=dict)              # item key -> the run's own words (manifest only, never on an event)
    cached: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0
    model: str = ""


def _norm(s: str) -> str:
    s = s.replace("\xad", "").replace("‑", "-").replace("‐", "-").replace("’", "'").replace("“", '"').replace("”", '"')
    return " ".join(s.casefold().split())


_ELLIPSIS = ("...", "…")


def quote_ok(quote: str, text: str) -> bool:
    """The quote occurs in the text. A quote shortened with "..." passes only if every fragment occurs literally, in order
    (found in the first live run: the model elides the middle of long headlines)."""
    q, t = _norm(quote), _norm(text)
    for e in _ELLIPSIS:
        q = q.replace(e, "\0")
    parts = [p.strip(" .\"'") for p in q.split("\0")]
    parts = [p for p in parts if p]
    if not parts:
        return False
    pos = 0
    for p in parts:
        i = t.find(p, pos)
        if i < 0:
            return False
        pos = i + len(p)
    return True


def cache_path(cache_dir: Path, model: str, inp: RubricInput) -> Path:
    h = hashlib.sha256(json.dumps([RUBRIC_VERSION, model, inp.key, inp.ticker, inp.company, inp.text]).encode("utf-8")).hexdigest()
    return Path(cache_dir) / f"{h[:40]}.json"


def user_message(batch: list[tuple[str, RubricInput]]) -> str:
    rows = [{"id": lid, "about": ("MARKET (no single company)" if i.ticker == "MACRO" else f"{i.company} (PSX: {i.ticker})"), "text": i.text}
            for lid, i in batch]
    return "Items:\n" + json.dumps(rows, ensure_ascii=False, indent=0)


CODES = ("llm_off", "history_rules_only", "budget", "provider_error", "invalid_output", "no_answer", "quote_mismatch")


def score_items(llm: LLM | None, inputs: list[RubricInput], budget: LLMBudget, cache_dir: Path, batch_size: int = 8,
                max_output_tokens: int = 2400, model: str | None = None, allow_new: set[str] | None = None) -> RubricRun:
    """`model`: whose cached answers to read when `llm` is None (a build without --llm still reads them). `allow_new`: keys that may
    be SENT (None = all). A cached answer is used for any input, so a later build gives an older item the answer it got before."""
    run = RubricRun(model=getattr(llm, "model", "") if llm else (model or ""))
    todo: list[RubricInput] = []

    def reject(key: str, code: str, why: str) -> None:
        run.rejected[key], run.detail[key] = code, why

    for inp in inputs:
        path = cache_path(cache_dir, run.model, inp) if run.model else None
        if path and path.exists():
            ans = RubricOut.model_validate(json.loads(path.read_text(encoding="utf-8"))["answer"])
            run.scores[inp.key] = ans
            run.cached += 1
        elif allow_new is not None and inp.key not in allow_new:
            reject(inp.key, "history_rules_only", "older than QUAL_LLM_RECENT_DAYS and never scored: rules only")
        else:
            todo.append(inp)
    if llm is None:
        for inp in todo:
            reject(inp.key, "llm_off", "LLM scoring off for this run")
        return run
    schema_json = json.dumps(RubricBatch.model_json_schema())
    for start in range(0, len(todo), batch_size):
        batch = [(f"i{n + 1}", inp) for n, inp in enumerate(todo[start:start + batch_size])]
        user = user_message(batch)
        est = estimate_tokens(SYSTEM, user, schema_json, max_output_tokens=max_output_tokens)
        if not budget.allows(est):
            for _, inp in batch + [(None, i) for i in todo[start + batch_size:]]:
                reject(inp.key, "budget", f"not scored by the LLM: {budget.stopped}")
            break
        budget.calls += 1
        run.calls += 1
        try:
            res = llm.complete_json_with_meta(SYSTEM, user, RubricBatch)
        except BadOutput as exc:
            budget.tokens += est
            for _, inp in batch:
                reject(inp.key, "invalid_output", f"LLM answer invalid: {str(exc)[:120]}")
            continue
        except LLMError as exc:                       # quota, rate limit, unreachable: stop asking for this run
            budget.tokens += est
            budget.stopped = f"{type(exc).__name__}: {str(exc)[:160]}"
            for _, inp in batch + [(None, i) for i in todo[start + batch_size:]]:
                reject(inp.key, "provider_error", f"not scored by the LLM: {budget.stopped}")
            break
        used = (res.meta.prompt_tokens or 0) + (res.meta.completion_tokens or 0)
        budget.tokens += used if used > 0 else est
        run.prompt_tokens += res.meta.prompt_tokens or 0
        run.completion_tokens += res.meta.completion_tokens or 0
        answers = {a.id: a for a in res.parsed.items}
        for lid, inp in batch:
            a = answers.get(lid)
            if a is None:
                reject(inp.key, "no_answer", "LLM gave no answer for this item")
                continue
            if not quote_ok(a.quote, inp.text):
                reject(inp.key, "quote_mismatch", f"LLM quote not found in the text sent ({a.quote[:60]!r}): answer rejected")
                continue
            ans = a.model_copy(update={"id": inp.key})
            run.scores[inp.key] = ans
            path = cache_path(cache_dir, run.model, inp)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"rubric": RUBRIC_VERSION, "model": res.meta.model, "answer": ans.model_dump()}, indent=1),
                            encoding="utf-8")
    return run

