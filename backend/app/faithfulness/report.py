"""The faithfulness report (Prompt 7, D36): what each check found, with a defined meaning for every number.

Every check gives a `CheckResult`: a score in [0, 1] with a one-line definition, an `available` flag (False when the check could not run: the level did not
include it, the model call failed, the judge abstained so there is nothing to flip ...), the concrete issues it found (role, claim id, evidence id, reason) and the
method (`deterministic`, `model_judged` or `mixed`). A score is never invented for a check that did not run: `score` is None and `reason_unavailable` says why.

The composite is the MINIMUM of the available scores ("weakest link", D36): a debate is only as faithful as its weakest part, and an average would let a
perfect structure hide ungrounded claims. The report keeps BOTH predictions: `plain_prediction` (exactly what the plain debate produced) and `final_prediction`
(after the policy: retry, lower confidence, abstain), so the two can be compared on the same evidence and model.

This module depends only on `app.schemas`, so the debate's run record can hold a report without a circular import.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas import Prediction

Level = Literal["L0", "L1", "L2"]
LEVELS: tuple[Level, ...] = ("L0", "L1", "L2")
Severity = Literal["fail", "note"]
Method = Literal["deterministic", "model_judged", "mixed"]
Support = Literal["supported", "partly", "unsupported"]
SUPPORT_VALUE: dict[str, float] = {"supported": 1.0, "partly": 0.5, "unsupported": 0.0}
REPORT_VERSION = "faith-v1-2026-11-13"
CHECK_ORDER = ("grounding", "alignment", "decision", "consistency", "flip")
HOLD_REASON = "hold: not enough reliable evidence"
CONTESTED_REASON = "contested: the plain and the re-checked debate disagree"
NO_INFERENCE = "no inference, only restated numbers"


def level_rank(level: str) -> int:
    return LEVELS.index(level)  # type: ignore[arg-type]


class Issue(BaseModel):
    """One concrete problem: which check, what code, whose claim, which evidence id, and why in one sentence."""

    model_config = ConfigDict(extra="forbid")

    check: str
    code: str
    role: str                                     # bull | bear | judge
    claim_id: str | None = None
    evidence_id: str | None = None
    reason: str
    severity: Severity = "fail"                   # "note": listed, does not lower a score (an assumption claim, a move that no item states but is inside the band)
    method: Method = "deterministic"

    def line(self) -> str:
        who = f"{self.claim_id}" if self.claim_id else self.role
        ev = f" [{self.evidence_id}]" if self.evidence_id else ""
        return f"{who}{ev}: {self.reason}"


class GroundingRow(BaseModel):
    """One claim (or the judge's decision) in the grounding table."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str                                 # B1, R2 ... or "judge"
    role: str
    kind: str
    l0_ok: bool                                   # no deterministic fault
    l1: Support | None = None                     # the model-judged support (L1), None when not asked or not answered
    l1_reason: str | None = None
    score: float                                  # min(l0, l1): 1, 0.5 or 0
    informative: bool | None = None               # the claim draws at least one inference (L1: an inference statement; L0: a cue word); False and score 1 = "grounded but uninformative"
    l1_share: float | None = None                 # grounded statements / counted statements (L1)


class CallRecord(BaseModel):
    """One extra model call made by the layer (the L1 check, a retry, an L2 rerun) with its cost; mirrors the debate's StepRecord."""

    model_config = ConfigDict(extra="forbid")

    step: str
    model: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: float = 0.0
    attempts: int = 0
    cached: bool = False
    raw_outputs: list[str] = Field(default_factory=list)
    parsed: dict | None = None
    error: str | None = None

    @property
    def tokens(self) -> int:
        return (self.prompt_tokens or 0) + (self.completion_tokens or 0)


class CheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    score: float | None = Field(default=None, ge=0, le=1)
    available: bool
    level: Level                                  # the lowest level at which this check runs
    method: Method
    definition: str                               # one sentence: what the score means
    reason_unavailable: str | None = None
    below_min: bool | None = None                 # score under the check's own minimum (report only; the policy acts on the composite)
    issues: list[Issue] = Field(default_factory=list)
    details: dict = Field(default_factory=dict)   # the numbers behind the score (rows, coverage, agreement, the flip parts ...)
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0

    @property
    def fails(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "fail"]


class RetryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str                                     # bull | bear | judge
    weakest_check: str
    feedback: str
    composite_before: float
    composite_after: float | None = None
    kept: Literal["retry", "original"] | None = None     # which answer the final prediction rests on
    outcome: str                                  # "improved", "not improved", "failed: ..."
    steps: list[str] = Field(default_factory=list)  # step names of the calls made (their records are in FaithfulnessReport.calls)
    prediction: Prediction | None = None          # what the re-checked debate predicts, whether or not it was kept (Prompt 7b: a flip must not be silent)
    capped_by_informative: bool = False           # the retried side's new claims only restate numbers (no inference claim): the composite may not rise above its pre-retry value


class FaithfulnessReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = REPORT_VERSION
    level: Level
    created_at: datetime
    model: str = ""
    checks: dict[str, CheckResult]
    composite: float | None = None
    composite_available: bool = False
    weakest: str | None = None                    # the check whose score is the composite
    retry_used: bool = False
    retry: RetryRecord | None = None
    actions: list[str] = Field(default_factory=list)    # what the policy did, in words
    plain_prediction: Prediction
    final_prediction: Prediction
    retried_prediction: Prediction | None = None  # the prediction of the re-checked debate (None: no retry completed); with `contested` it differs from the plain one in direction
    contested: bool = False                       # a kept retry ended in another direction than the plain debate (Prompt 7b, D37)
    contested_reason: str | None = None
    contested_policy: str | None = None           # "hold" or "adopt": what was done about it
    informative: bool | None = None               # False: a side has claims and none draws an inference ("no inference, only restated numbers")
    informative_note: str | None = None
    token_guard: dict = Field(default_factory=dict)   # the budget, what was spent, what L2 needs and whether it was started
    thresholds: dict[str, float] = Field(default_factory=dict)
    template_versions: dict[str, str] = Field(default_factory=dict)
    calls: list[CallRecord] = Field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0
    notes: list[str] = Field(default_factory=list)
    error: str | None = None                      # a failure inside the layer itself; the plain prediction is then the final one

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def issues(self) -> list[Issue]:
        out = [i for c in self.checks.values() for i in c.issues if i.severity == "fail"]
        out += [i for c in self.checks.values() for i in c.issues if i.severity != "fail"]
        return out

    def check(self, name: str) -> CheckResult | None:
        return self.checks.get(name)


def composite_of(checks: dict[str, CheckResult]) -> tuple[float | None, str | None]:
    """The weakest available score and the check it belongs to (ties: the first in CHECK_ORDER)."""
    best: tuple[float, str] | None = None
    for name in CHECK_ORDER:
        c = checks.get(name)
        if c is None or not c.available or c.score is None:
            continue
        if best is None or c.score < best[0]:
            best = (c.score, name)
    return (best[0], best[1]) if best else (None, None)


def _pred_line(p: Prediction) -> str:
    if p.abstained:
        return f"HOLD ({HOLD_REASON}), range {p.range_low_pct:+.2f}% to {p.range_high_pct:+.2f}%"
    return f"{p.direction}, expected {p.expected_move_pct:+.2f}% (range {p.range_low_pct:+.2f}% to {p.range_high_pct:+.2f}%), confidence {p.confidence:.2f}"


def render_report(r: FaithfulnessReport) -> str:
    """The report as readable text (the CLI prints it)."""
    L = [f"FAITHFULNESS  level {r.level}  composite {r.composite:.2f} (weakest: {r.weakest})" if r.composite is not None else
         f"FAITHFULNESS  level {r.level}  composite not available"]
    for name in CHECK_ORDER:
        c = r.checks.get(name)
        if c is None:
            continue
        if c.available and c.score is not None:
            L.append(f"  {name:<12} {c.score:.2f}  [{c.method}]{'  BELOW MIN' if c.below_min else ''}  {c.definition}")
        else:
            L.append(f"  {name:<12} n/a   not available: {c.reason_unavailable}")
        for i in c.issues:
            L.append(f"      {'!' if i.severity == 'fail' else '-'} {i.line()}")
    if r.informative is False and r.informative_note:
        L.append(f"  informative: NO - {r.informative_note}")
    if r.contested:
        L.append(f"  CONTESTED ({r.contested_policy}): {r.contested_reason}")
    if r.token_guard.get("l2_need"):
        g = r.token_guard
        L.append(f"  token guard: L2 needs about {g['l2_need']:,} tokens ({g.get('l2_calls', '?')} calls); " + ("started" if g.get("l2_started") else f"NOT started: {g.get('l2_note', '')}"))
    if r.retry:
        L.append(f"  retry: {r.retry.role} (weakest {r.retry.weakest_check}), composite {r.retry.composite_before:.2f} -> "
                 + (f"{r.retry.composite_after:.2f}" if r.retry.composite_after is not None else "n/a") + f"; {r.retry.outcome}; kept {r.retry.kept}")
    for a in r.actions:
        L.append(f"  action: {a}")
    for n in r.notes:
        L.append(f"  note: {n}")
    if r.error:
        L.append(f"  LAYER ERROR: {r.error}")
    L += [f"  plain: {_pred_line(r.plain_prediction)}", f"  final: {_pred_line(r.final_prediction)}"]
    if r.retried_prediction is not None:
        L.append(f"  retried: {_pred_line(r.retried_prediction)}")
    L += [f"  layer cost: {r.tokens:,} tokens (prompt {r.prompt_tokens:,}, completion {r.completion_tokens:,}), {len(r.calls)} calls, {r.seconds:.1f} s"]
    return "\n".join(L)
