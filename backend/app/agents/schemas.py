"""Schemas of the plain debate (Prompt 6, D35): what the agents and the judge must return, and the record of one run.

"Plain" means these are checked by Pydantic and nothing else. Validators here are STRUCTURAL (bounds, counts, word limits, "an abstention is flat",
"the expected move lies inside the range", "a call that does not abstain names the evidence that decided it"); each one costs a corrective retry
or a 502 on a free tier, so nothing semantic lives here. Whether a cited id exists, a number matches its item, a verdict covers every claim, the
range agrees with the base rate or the direction agrees with the scores is computed AFTER the fact (`diagnostics.py`, and the four faithfulness
checks of Prompt 7) and stored as flags; where each check attaches is in `docs/faithfulness.md`.

Claim ids are unique across the two sides (B1... for the bull, R1... for the bear) because the judge's verdicts, the rebuttals and the alignment
check key on them. `QuotedNumber` is the one of `docs/faithfulness.md` (value, unit, item id), written by the agent itself.
"""

import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.faithfulness.report import FaithfulnessReport
from app.schemas import Direction, Prediction

ClaimKind = Literal["quant", "qual", "market", "risk", "assumption"]      # assumption (Prompt 7, D36): a rule of thumb or general knowledge not in the evidence; never evidence-grounded
Verdict = Literal["accepted", "partly", "rejected"]
Role = Literal["bull", "bear"]
CLAIM_ID = re.compile(r"^([BR])(\d{1,2})$")
ROLE_PREFIX = {"bull": "B", "bear": "R"}
MAX_CLAIMS = 5
MAX_RATIONALE_WORDS = 120


class QuotedNumber(BaseModel):
    """A number a claim quotes, linked by the agent to the item it comes from (`docs/faithfulness.md`, grounding)."""

    model_config = ConfigDict(extra="forbid")

    value: float
    unit: str = Field(default="", max_length=20, description="for example %, PKR, points, days, or empty for a plain number")
    item_id: str = Field(min_length=1, description="id of the evidence item the number is taken from")


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="B1, B2 ... for the bull; R1, R2 ... for the bear (unique across both sides)")
    text: str = Field(min_length=1, max_length=500, description="one or two sentences; every number in it must come from a cited item")
    evidence_ids: list[str] = Field(default_factory=list, max_length=8, description="ids of the numbered evidence this claim rests on; every claim must cite")
    kind: ClaimKind                        # "assumption": relies on general market knowledge or a rule of thumb that no item states; written with no evidence ids
    numbers_used: list[QuotedNumber] = Field(default_factory=list, max_length=8)
    rebuts: list[str] = Field(default_factory=list, max_length=5, description="rebuttal round only: ids of the OPPONENT's claims this claim answers")

    @field_validator("id")
    @classmethod
    def _id_shape(cls, v: str) -> str:
        if not CLAIM_ID.match(v):
            raise ValueError(f"claim id must look like B1 (bull) or R1 (bear), got {v!r}")
        return v

    @field_validator("rebuts")
    @classmethod
    def _rebuts_shape(cls, v: list[str]) -> list[str]:
        for r in v:
            if not CLAIM_ID.match(r):
                raise ValueError(f"rebuts must list claim ids like B1 or R2, got {r!r}")
        return v


class AgentArgument(BaseModel):
    """One side's case. In the rebuttal round the same schema is used: the claims then carry `rebuts`."""

    model_config = ConfigDict(extra="forbid")

    role: Role
    stance: str = Field(min_length=1, max_length=400, description="one sentence: the position argued, with its main uncertainty")
    claims: list[Claim] = Field(min_length=1, max_length=MAX_CLAIMS)
    key_risks: list[str] = Field(default_factory=list, max_length=4, description="what could make this side wrong")
    confidence: float = Field(ge=0, le=1, description="0 to 1: how likely this side is to be right, not how strongly it is worded")

    @field_validator("key_risks")
    @classmethod
    def _risk_length(cls, v: list[str]) -> list[str]:
        if any(len(r) > 300 for r in v):
            raise ValueError("each key risk must be at most 300 characters")
        return v

    @model_validator(mode="after")
    def _ids_belong_to_the_role(self) -> "AgentArgument":
        prefix = ROLE_PREFIX[self.role]
        seen: set[str] = set()
        for c in self.claims:
            if not c.id.startswith(prefix):
                raise ValueError(f"a {self.role} claim id must start with {prefix}, got {c.id}")
            if c.id in seen:
                raise ValueError(f"duplicate claim id {c.id}")
            seen.add(c.id)
        return self


class ClaimVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: str
    verdict: Verdict
    reason: str = Field(min_length=1, max_length=300, description="one sentence")
    evidence_ids: list[str] = Field(default_factory=list, max_length=6)

    @field_validator("claim_id")
    @classmethod
    def _id_shape(cls, v: str) -> str:
        if not CLAIM_ID.match(v):
            raise ValueError(f"claim_id must look like B1 or R1, got {v!r}")
        return v


class JudgeDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direction: Direction
    expected_move_pct: float = Field(description="expected average % move over the horizon, before fees; inside the range")
    range_low_pct: float
    range_high_pct: float
    confidence: float = Field(ge=0, le=1)
    abstain: bool = Field(description="true (with direction flat) when the evidence does not support a direction or bull and bear are close")
    bull_score: float = Field(ge=0, le=10)
    bear_score: float = Field(ge=0, le=10)
    decisive_evidence_ids: list[str] = Field(default_factory=list, max_length=8, description="ids of the evidence that decided the outcome")
    claim_verdicts: list[ClaimVerdict] = Field(default_factory=list, max_length=4 * MAX_CLAIMS, description="one verdict for every claim of both sides")
    rationale: str = Field(min_length=1, description="at most 120 words")
    what_would_change_my_mind: str = Field(min_length=1, max_length=400)

    @field_validator("rationale")
    @classmethod
    def _rationale_words(cls, v: str) -> str:
        n = len(v.split())
        if n > MAX_RATIONALE_WORDS:
            raise ValueError(f"rationale has {n} words, the limit is {MAX_RATIONALE_WORDS}")
        return v

    @model_validator(mode="after")
    def _structure(self) -> "JudgeDecision":
        if self.range_low_pct > self.range_high_pct:
            raise ValueError(f"range_low_pct {self.range_low_pct} is above range_high_pct {self.range_high_pct}")
        if not (self.range_low_pct <= self.expected_move_pct <= self.range_high_pct):
            raise ValueError(f"expected_move_pct {self.expected_move_pct} must lie within [{self.range_low_pct}, {self.range_high_pct}]")
        if self.abstain and self.direction != "flat":
            raise ValueError("an abstention must have direction flat")
        if not self.abstain and not self.decisive_evidence_ids:
            raise ValueError("a decision that does not abstain must list the evidence that decided it (decisive_evidence_ids)")
        return self


def prediction_from(decision: JudgeDecision, ticker: str, as_of: date, horizon_days: int) -> Prediction:
    """The shared `Prediction` of a decision. An abstention becomes direction flat, expected move 0 and confidence 0 ("hold: not enough reliable
    evidence"), its range widened to include 0 so the model's own consistency rule holds; the model's numbers stay in the stored decision."""
    if decision.abstain:
        return Prediction(ticker=ticker, as_of=as_of, horizon_days=horizon_days, direction="flat", expected_move_pct=0.0,
                          range_low_pct=min(decision.range_low_pct, 0.0), range_high_pct=max(decision.range_high_pct, 0.0), confidence=0.0,
                          abstained=True, cited_ids=list(decision.decisive_evidence_ids))
    return Prediction(ticker=ticker, as_of=as_of, horizon_days=horizon_days, direction=decision.direction,
                      expected_move_pct=decision.expected_move_pct, range_low_pct=decision.range_low_pct, range_high_pct=decision.range_high_pct,
                      confidence=decision.confidence, abstained=False, cited_ids=list(decision.decisive_evidence_ids))


# --- the record of one run ---------------------------------------------------------------

class PromptRecord(BaseModel):
    """What was sent for one step, and the template it came from."""

    model_config = ConfigDict(extra="forbid")

    step: str                              # bull, bear, bull_rebuttal, bear_rebuttal, judge
    template: str                          # bull, bear or judge
    template_version: str
    template_sha256: str
    system: str
    user: str


class StepRecord(BaseModel):
    """One model call: its raw answers, the parsed output, tokens, time, attempts and whether the cache answered."""

    model_config = ConfigDict(extra="forbid")

    step: str
    model: str = ""
    raw_outputs: list[str] = Field(default_factory=list)     # the answer as written (the accepted one, or every rejected one on failure)
    parsed: dict | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: float = 0.0
    attempts: int = 0
    cached: bool = False
    fallback_from: list[str] = Field(default_factory=list)
    error: str | None = None


class TemplateRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str
    sha256: str


class DebateRun(BaseModel):
    """Everything about one debate, stored as one record (`debate_runs`). The outputs are also kept as parsed objects for quick use."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    created_at: datetime
    ticker: str
    as_of: date
    horizon_days: int
    question: str | None = None
    status: Literal["ok", "failed"] = "ok"
    error: str | None = None                # readable message of what stopped the run
    error_kind: str | None = None           # quota_exhausted, rate_limited, provider_unreachable, auth_error, model_not_found, invalid_output, unavailable
    failed_step: str | None = None
    rounds: int = 1
    provider: str = ""
    model: str = ""
    snapshot: str = ""
    store_fingerprint: str = ""
    bundle_hash: str = ""                   # sha256 of the whole as-of bundle (every item), before the budget cut
    context_hash: str = ""                  # sha256 of the text the agents saw
    context_ids: list[str] = Field(default_factory=list)      # ids shown to the agents, in order
    budget_tokens: int = 0
    context_tokens: int = 0
    templates: dict[str, TemplateRecord] = Field(default_factory=dict)
    prompts: list[PromptRecord] = Field(default_factory=list)
    steps: list[StepRecord] = Field(default_factory=list)
    bull: AgentArgument | None = None
    bear: AgentArgument | None = None
    bull_rebuttal: AgentArgument | None = None
    bear_rebuttal: AgentArgument | None = None
    judge: JudgeDecision | None = None
    prediction: Prediction | None = None                      # what the PLAIN debate produced (never changed by the faithfulness layer)
    plain_prediction: Prediction | None = None                # the same, kept under its explicit name next to final_prediction
    final_prediction: Prediction | None = None                # after the faithfulness layer (Prompt 7): None when the layer did not run
    faithfulness: FaithfulnessReport | None = None            # the layer's report; None for a plain run
    flags: list[str] = Field(default_factory=list)            # diagnostics computed after the fact (diagnostics.py); nothing here blocks a run
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    attempts: int = 0                       # model answers asked for, summed over the steps (a corrective retry counts)
    cache_hits: int = 0
    outcome: dict | None = None             # set later by the outcome tracker (what the market actually did)

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens
