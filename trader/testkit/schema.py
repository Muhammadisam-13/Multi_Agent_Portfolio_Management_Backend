"""Shared records of the testkit: questions, outcomes and answers (the same answer schema for the app and the plain chats).

The testkit is NOT part of the app (docs/testkit.md). It imports `app.*` for the evidence store, the debate and the claim checks, and nothing in `app`
imports it. Rule: an outcome (what the market did after `as_of`) lives only in outcomes.jsonl and is read by the scorer alone; no prompt, no runner and no
import script opens that file (a test enforces it).
"""

import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ROOT = Path(__file__).resolve().parent
QUESTIONS = ROOT / "questions.jsonl"
OUTCOMES = ROOT / "outcomes.jsonl"
RESPONSES = ROOT / "responses"
PROMPT_TEMPLATE = ROOT / "baseline_prompt.md"

HORIZONS = (1, 2, 5)
FLAT_BAND_PCT = 0.5          # |move| below this many percent counts as "flat". Stated up front, never tuned on a result.
SOURCES = ("app-plain", "app-faithful", "claude", "chatgpt")
CHAT_SOURCES = ("claude", "chatgpt")
MAX_CLAIMS = 12

Direction = Literal["up", "down", "flat"]
AnswerStatus = Literal["ok", "unparseable"]


class Question(BaseModel):
    """Inputs only: nothing here may depend on what happened after `as_of`."""

    model_config = ConfigDict(extra="forbid")

    id: str
    ticker: str
    as_of: date
    horizon_days: int
    question: str
    snapshot: str
    snapshot_items_sha256: str
    bundle_items: int                      # items in the as-of bundle
    bundle_non_price_items: int            # announcements, filings, news, tone, qual cards: 0 means a quant-only bundle
    selection_rule: str

    @field_validator("horizon_days")
    @classmethod
    def _h(cls, v: int) -> int:
        if v not in HORIZONS:
            raise ValueError(f"horizon_days must be one of {HORIZONS}")
        return v


class Outcome(BaseModel):
    """What the market did. Read by the scorer only."""

    model_config = ConfigDict(extra="forbid")

    id: str
    ticker: str
    as_of: date
    horizon_days: int
    base_date: date
    base_close: float
    end_date: date
    end_close: float
    move_pct: float
    direction: Direction                   # up / down beyond +-FLAT_BAND_PCT, else flat
    band_pct: float = FLAT_BAND_PCT
    snapshot: str
    snapshot_items_sha256: str

    @model_validator(mode="after")
    def _after(self) -> "Outcome":
        if self.end_date <= self.as_of:
            raise ValueError("an outcome must be dated after as_of")
        return self


class AnswerClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=700)
    source: str = Field(default="", max_length=400)         # an evidence id, or a name / URL as the chat wrote it
    fact_date: date | None = None                           # the date the fact refers to


class Answer(BaseModel):
    """One answer to one question by one source, as recorded. Never edited afterwards."""

    model_config = ConfigDict(extra="forbid")

    question_id: str
    source: str
    run: int = Field(ge=1, le=9)
    model_name: str = Field(min_length=1)                   # as displayed (chats) or provider:model (app)
    asked_at_utc: datetime
    web_search: bool | None = None                          # chats: was web search / browsing on? app: None (it reads the snapshot only)
    plan: str = ""                                          # chats: free tier / paid plan as displayed
    prompt_sha256: str = ""
    status: AnswerStatus = "ok"
    raw_text: str | None = None                             # kept for an unparseable answer
    problem: str | None = None
    direction: Direction | None = None
    abstained: bool = False
    confidence: float | None = Field(default=None, ge=0, le=1)
    expected_move_pct: float | None = None
    claims: list[AnswerClaim] = Field(default_factory=list, max_length=MAX_CLAIMS)
    extra: dict = Field(default_factory=dict)               # app: run id, faithfulness composite, tokens ...

    @field_validator("source")
    @classmethod
    def _s(cls, v: str) -> str:
        if v not in SOURCES:
            raise ValueError(f"source must be one of {SOURCES}")
        return v

    @field_validator("asked_at_utc")
    @classmethod
    def _aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("asked_at_utc must carry a time zone")
        return v

    @model_validator(mode="after")
    def _ok_needs_call(self) -> "Answer":
        if self.status == "ok":
            if self.direction is None or self.confidence is None:
                raise ValueError("an ok answer needs a direction and a confidence")
            if self.abstained and self.direction != "flat":
                raise ValueError("an abstention must have direction flat")
        else:
            if not self.raw_text:
                raise ValueError("an unparseable answer keeps its raw text")
        return self

    @property
    def call(self) -> str:
        """What the answer decided, for agreement: 'hold' (abstained) or the direction."""
        return "hold" if self.abstained else (self.direction or "none")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_jsonl(path: Path, model: type[BaseModel]) -> list:
    return [model.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: list[BaseModel]) -> None:
    path.write_text("".join(r.model_dump_json() + "\n" for r in rows), encoding="utf-8")


def load_questions(path: Path = QUESTIONS) -> dict[str, Question]:
    return {q.id: q for q in read_jsonl(path, Question)}


def load_outcomes(path: Path = OUTCOMES) -> dict[str, Outcome]:
    return {o.id: o for o in read_jsonl(path, Outcome)}


def answer_path(root: Path, source: str, question_id: str, run: int) -> Path:
    return root / source / f"{question_id}__run{run}.json"


def save_answer(root: Path, a: Answer, overwrite: bool = False) -> Path:
    p = answer_path(root, a.source, a.question_id, a.run)
    if p.exists() and not overwrite:
        raise FileExistsError(f"{p} already exists: answers are never edited afterwards (use a new run number)")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(a.model_dump_json(indent=1), encoding="utf-8")
    return p


def load_answers(root: Path = RESPONSES) -> list[Answer]:
    out = []
    for p in sorted(root.glob("*/*.json")):
        out.append(Answer.model_validate_json(p.read_text(encoding="utf-8")))
    return out


def realised_direction(move_pct: float, band: float = FLAT_BAND_PCT) -> Direction:
    return "up" if move_pct > band else "down" if move_pct < -band else "flat"
