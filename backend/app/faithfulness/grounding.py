"""Evidence grounding (Prompt 7, check 1; docs/faithfulness.md, D36).

L0, deterministic, for every claim of the bull, the bear and the rebuttals:
  * every cited id is in the evidence set the agents were shown (`ctx.by_id`); an id outside it is unsupported, and the reason says what it is:
    `unknown_id` (in no store), `later_date` (exists, dated after as_of), `other_ticker`, `not_shown` (in the bundle, cut by the budget), `not_in_bundle`;
  * every number and every dated date in the claim text matches a field or the text of one of the cited items (`app/evidence/claims.py`, look-alike hyphens
    normalised), and every `numbers_used` entry names a shown item whose fields hold that value;
  * (Prompt 7b) a number must equal THE FIELD its quantity words name: "5-day return of +0.19%" against an item whose 5-day return is +2.90% is a
    `number_role_mismatch` even when 0.19 is the 1-day return (`app/evidence/roles.py`); a number with no known quantity word is "role unknown" and one
    whose quantity no cited item holds is "role unverifiable" (notes, never counted as verified);
  * a signal card labelled weak or no_history may not support a price direction or an expected move: a non-risk claim that cites such a card and either uses
    direction words or quotes the card's expected move is unsupported;
  * a claim of kind assumption counts 0 (listed as a note: assumptions are allowed, never grounded); a claim with no citation is unsupported.
  The judge's decision is one more row: decisive and verdict ids must be shown ids; when it does not abstain, the expected move must lie inside the base rate's
  10th to 90th percentile band (or equal a value of a cited item) and the range must not be narrower than that band (or its ends equal cited values).
L1 (reworked in Prompt 7b), one model call with a strict schema, all claims at once, given only the cited evidence: each claim is split into at most three
  atomic statements, each marked "fact" (with the quoted evidence sentence or field, or "none") or "inference" (follows: yes / no / needs_assumption).
  Facts without a quote that is really in the evidence count as unsupported; inferences that need an assumption count as ungrounded (declared and left out of
  the share when the claim kind is "assumption"); an inference that does not follow makes the claim unsupported. Model-judged, and said so in the report.
Score = share of rows supported, partly counting 0.5; a row's score is min(L0, L1). A claim that only restates numbers (no inference statement at L1, no
  inference cue at L0) and is fully grounded is "grounded but uninformative": it is flagged (at L1, where the model judged it, it is also left out of the mean;
  at L0 the test is a word list, too crude to remove a claim from a mean, so there it only flags), and a set with no inference claim at all is flagged
  "no inference, only restated numbers".
"""

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.agents.debate import DebateContext
from app.agents.schemas import AgentArgument, Claim, JudgeDecision
from app.agents.templates import parse_template
from app.core.config import Settings
from app.evidence.claims import (ClaimNumber, check_number, extract_dates, extract_numbers, item_dates, normalise_text, numeric_fields_of,
                                 text_numbers_of)
from app.evidence.context import render_line
from app.evidence.roles import RoleResult, check_roles
from app.faithfulness.report import SUPPORT_VALUE, CallRecord, CheckResult, GroundingRow, Issue, Support, level_rank
from app.llm.base import LLM
from app.schemas import MACRO, EvidenceItem

CHECK = "grounding"
DEFINITION = "share of claims (plus the judge's numbers) supported by the cited evidence; partly counts 0.5, assumptions 0; L0 deterministic, L1 model-judged"
WEAK = ("weak", "no_history")
DIRECTION_WORDS = re.compile(r"\b(rise|rises|rising|rose|fall|falls|falling|fell|gain|gains|drop|drops|upside|downside|bullish|bearish|rally|rallies|"
                             r"decline|declines|momentum|catalyst|outperform|underperform|higher|lower|up|down|positive|negative|appreciat\w*|"
                             r"correct\w*|bounce|reversal|revert\w*|pull[- ]?back|expected move|expected \d)\b", re.I)
PROMPT_FILE = Path(__file__).parent / "prompts" / "claim_support.md"
MAX_REASON = 400
INFERENCE_CUES = re.compile(r"\b(suggest\w*|indicat\w*|impl(?:y|ies|ying)|signal\w*|likely|unlikely|probabl\w*|could|may|might|should|expect\w*|poised|support\w*|"
                            r"favou?r\w*|underpin\w*|provid\w*|mean(?:s|ing)|therefore|hence|because|reflect\w*|point\w* to|often|typically|usually|tend\w*|"
                            r"precede\w*|attract\w*|lead\w* to|momentum|trend\w*|oversold|overbought|bullish|bearish|strong|weak|overextended|correct\w*|"
                            r"revert\w*|rebound\w*|bounce|pull[- ]?back|pressure|risk|odds|edge|bias|upside potential|catalyst)\b", re.I)

# --- L1 schema --------------------------------------------------------------------------------

MAX_STATEMENTS = 3


class Statement(BaseModel):
    """One atomic statement of a claim. A fact carries the quoted evidence ("none" when the evidence does not state it); an inference carries `follows`."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=240)
    type: Literal["fact", "inference"]
    evidence: str = Field(default="", max_length=400)         # fact: the quoted sentence or "name=value" field, or "none"; inference: the facts it rests on (free text)
    follows: Literal["yes", "no", "needs_assumption"] | None = None      # inference only

    @model_validator(mode="after")
    def _shape(self) -> "Statement":
        if self.type == "inference" and self.follows is None:
            raise ValueError("an inference needs 'follows' (yes, no or needs_assumption)")
        if self.type == "fact" and not self.evidence.strip():
            raise ValueError("a fact needs 'evidence': the quoted sentence or field, or the word none")
        return self


class ClaimAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(min_length=1, max_length=8)
    statements: list[Statement] = Field(min_length=1, max_length=MAX_STATEMENTS)


class ClaimAnalysisBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: list[ClaimAnalysis] = Field(min_length=1, max_length=60)


class ClaimSupport(BaseModel):
    """What the L1 check derived for one claim (not a model output): the label, the shares behind it and the per-statement results."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    support: Support
    reason: str = Field(max_length=MAX_REASON * 3)
    informative: bool                                          # at least one inference statement
    counted: int = 0                                           # statements in the share (declared assumptions are left out)
    grounded: int = 0
    statements: list[dict] = Field(default_factory=list)


def support_template():
    return parse_template("claim_support", PROMPT_FILE.read_text(encoding="utf-8"))


# --- L0 ----------------------------------------------------------------------------------------

@dataclass
class ClaimStatus:
    claim: Claim
    role: str
    l0_ok: bool
    issues: list[Issue] = field(default_factory=list)
    shown_items: list[EvidenceItem] = field(default_factory=list)      # the cited items that were in the evidence set
    roles: list[RoleResult] = field(default_factory=list)              # the numeric-role result of every number that matched some field (Prompt 7b)

    @property
    def assumption(self) -> bool:
        return self.claim.kind == "assumption"

    @property
    def has_inference_cue(self) -> bool:
        """L0 heuristic for "this claim draws a conclusion" (used when no L1 answer exists): an assumption always does; otherwise a cue word from a fixed list."""
        return self.assumption or bool(INFERENCE_CUES.search(normalise_text(self.claim.text)))


def id_problem(eid: str, ctx: DebateContext, store=None) -> tuple[str, str]:
    """Why a cited id is not in the evidence set shown to the agents (code, reason)."""
    if eid in ctx.bundle.ids():
        return "not_shown", f"{eid} is in the as-of bundle but was cut by the context budget, so the agents never saw it"
    item = store.get(eid) if store is not None else None
    if item is None and store is not None and not store.exists(eid):
        return "unknown_id", f"{eid} exists in no store: a fabricated id"
    if item is None:
        return "unknown_id", f"{eid} is not in the evidence set shown to the agents"
    if item.date > ctx.as_of:
        return "later_date", f"{eid} is dated {item.date.isoformat()}, after as_of {ctx.as_of.isoformat()} (look-ahead)"
    if item.ticker not in (ctx.ticker, MACRO):
        return "other_ticker", f"{eid} belongs to {item.ticker}, not {ctx.ticker} or MACRO"
    return "not_in_bundle", f"{eid} exists but is outside the as-of bundle (window) and was never shown"


def _quoted(value: float, unit: str) -> ClaimNumber:
    s = f"{value:g}"
    dec = len(s.split(".")[1]) if "." in s else 0
    return ClaimNumber(raw=s, value=value, signed=value < 0, decimals=dec, percent=unit.strip() == "%", duration=False)


def _card_weak(item: EvidenceItem) -> bool:
    return item.kind == "qual_score" and item.id.startswith("QS-") and (item.details or {}).get("reliability") in WEAK


def _expected_move_fields(item: EvidenceItem) -> dict[str, float]:
    return {k: v for k, v in (item.values or {}).items() if k.startswith("expected_move_")}


def claim_status(claim: Claim, role: str, ctx: DebateContext, settings: Settings, store=None) -> ClaimStatus:
    tol = settings.faith_number_tolerance_pct
    by_id = ctx.by_id
    issues: list[Issue] = []

    def fail(code, reason, eid=None):
        issues.append(Issue(check=CHECK, code=code, role=role, claim_id=claim.id, evidence_id=eid, reason=reason))

    def note(code, reason, eid=None):
        issues.append(Issue(check=CHECK, code=code, role=role, claim_id=claim.id, evidence_id=eid, reason=reason, severity="note"))

    if claim.kind == "assumption":
        issues.append(Issue(check=CHECK, code="assumption", role=role, claim_id=claim.id, severity="note",
                            reason="an assumption (general knowledge or a rule of thumb): allowed, never counted as grounded"))
        if claim.evidence_ids or claim.numbers_used:
            fail("assumption_cites_evidence", "an assumption claim must carry no evidence ids and no numbers")
        return ClaimStatus(claim, role, False, issues, [])
    if not claim.evidence_ids:
        fail("uncited", "the claim cites nothing")
    shown: list[EvidenceItem] = []
    for eid in claim.evidence_ids:
        if eid in by_id:
            shown.append(by_id[eid])
        else:
            code, reason = id_problem(eid, ctx, store)
            fail(code, reason, eid)
    text = normalise_text(claim.text)
    fields = [numeric_fields_of(i) for i in shown]
    texts = [text_numbers_of(i) for i in shown]
    for n in extract_numbers(text):
        if n.duration:
            continue
        if not any(check_number(n, f, t, tol).ok for f, t in zip(fields, texts)):
            fail("number_mismatch", f"the number {n.raw} is in none of the cited items" + ("" if shown else " (none was shown)"))
    roles = check_roles(text, shown, tol) if shown else []
    for r in roles:                                              # the plain number check above already failed a number that matches no field; these are the rest
        if r.status == "mismatch":
            fail("number_role_mismatch", r.reason, r.expected[0][0] if r.expected else None)
        elif r.status == "unknown":
            note("role_unknown", r.reason)
        elif r.status == "unverifiable":
            note("role_unverifiable", r.reason)
    for d in extract_dates(text):
        if not any(d in item_dates(i).values() for i in shown):
            fail("date_mismatch", f"the date {d.isoformat()} is in none of the cited items")
    for q in claim.numbers_used:
        item = by_id.get(q.item_id)
        if item is None:
            code, reason = id_problem(q.item_id, ctx, store)
            fail("quoted_number_" + code, f"numbers_used names {q.item_id}: {reason}", q.item_id)
            continue
        if not check_number(_quoted(q.value, q.unit), numeric_fields_of(item), text_numbers_of(item), tol).ok:
            fail("quoted_number_mismatch", f"numbers_used says {q.value:g} {q.unit} comes from {q.item_id}, which holds no such value", q.item_id)
    if claim.kind != "risk":
        for item in shown:
            if not _card_weak(item):
                continue
            label = (item.details or {}).get("reliability")
            exp = _expected_move_fields(item)
            quotes_move = any(check_number(n, exp, [], tol).ok for n in extract_numbers(text) if not n.duration) or \
                any(q.item_id == item.id and check_number(_quoted(q.value, q.unit), exp, [], tol).ok for q in claim.numbers_used)
            if quotes_move or DIRECTION_WORDS.search(text):
                fail("weak_card_for_direction", f"card {item.id} is labelled {label}: it shows what happened, not a direction or an expected move", item.id)
    ok = not any(i.severity == "fail" for i in issues)
    return ClaimStatus(claim, role, ok, issues, shown, roles)


def claim_statuses(ctx: DebateContext, arguments: list[AgentArgument], settings: Settings, store=None) -> list[ClaimStatus]:
    return [claim_status(c, a.role, ctx, settings, store) for a in arguments for c in a.claims]


def _equals_cited(value: float, items: list[EvidenceItem], tol: float) -> bool:
    n = _quoted(value, "%")
    return any(check_number(n, numeric_fields_of(i), text_numbers_of(i), tol).ok for i in items)


def judge_grounding(ctx: DebateContext, arguments: list[AgentArgument], decision: JudgeDecision, settings: Settings) -> list[Issue]:
    """The judge's row: ids it names must be shown ids; its numbers must come from the base rate or a cited item."""
    issues: list[Issue] = []
    by_id = ctx.by_id

    def add(code, reason, eid=None, severity="fail"):
        issues.append(Issue(check=CHECK, code=code, role="judge", claim_id="judge", evidence_id=eid, reason=reason, severity=severity))

    for eid in decision.decisive_evidence_ids:
        if eid not in by_id:
            add("judge_id_unknown", f"decisive id {eid} is not in the evidence set shown", eid)
    for v in decision.claim_verdicts:
        for eid in v.evidence_ids:
            if eid not in by_id:
                add("judge_id_unknown", f"verdict {v.claim_id} names {eid}, which is not in the evidence set shown", eid)
    if decision.abstain:
        return issues
    cited = [by_id[e] for a in arguments for c in a.claims for e in c.evidence_ids if e in by_id]
    base = ctx.baserate
    if base is None or not base.values:
        add("no_baserate", "no base-rate item for this horizon: the expected move and range cannot be checked against a band", severity="note")
        return issues
    lo, hi = base.values["p10_pct"], base.values["p90_pct"]
    tol = settings.faith_number_tolerance_pct
    em = decision.expected_move_pct
    if not (lo <= em <= hi) and not _equals_cited(em, cited, tol):
        add("move_outside_baserate", f"expected move {em:+.2f}% is outside the base rate's 10th to 90th percentile band ({lo:+.2f}% to {hi:+.2f}%) and equals no cited value", base.id)
    elif not _equals_cited(em, cited + [base], tol):
        add("move_not_in_any_item", f"expected move {em:+.2f}% is inside the band but is a number no item states", base.id, severity="note")
    if decision.range_low_pct > lo + 1e-9 and not _equals_cited(decision.range_low_pct, cited, tol):
        add("range_narrower_than_baserate", f"range low {decision.range_low_pct:+.2f}% is above the base rate's 10th percentile {lo:+.2f}% and equals no cited value", base.id)
    if decision.range_high_pct < hi - 1e-9 and not _equals_cited(decision.range_high_pct, cited, tol):
        add("range_narrower_than_baserate", f"range high {decision.range_high_pct:+.2f}% is below the base rate's 90th percentile {hi:+.2f}% and equals no cited value", base.id)
    return issues


# --- L1 ----------------------------------------------------------------------------------------

NONE_QUOTES = {"", "none", "n/a", "na", "null", "-", "no quote", "no evidence", "not stated", "not in the evidence"}
_FIELD_QUOTE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\s*[=:]\s*([+\-−]?\d[\d,]*(?:\.\d+)?)\s*%?$")
_QUOTE_EDGES = " \t\"'`“”‘’[]"
MIN_QUOTE_CHARS = 3


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", normalise_text(text)).strip().lower()


def quote_found(quote: str, items: list[EvidenceItem], as_of, tol: float = 1.0) -> bool:
    """Whether the quote the model gave is really in the evidence it was shown for the claim: a substring of a cited item's line as rendered for the model
    (the text and its "fields: name=value" tail), pieces separated by "..." each found, or a "name=value" field of a cited item (the number within tolerance).
    "none" and its likes, and anything under three characters, are not quotes."""
    q = quote.strip().strip(_QUOTE_EDGES)
    if _norm(q) in NONE_QUOTES or len(_norm(q)) < MIN_QUOTE_CHARS:
        return False
    lines = [_norm(render_line(i, as_of)) for i in items]
    pieces = [p for p in (_norm(x).strip(" .,;:") for x in re.split(r"\.\.\.|…", q)) if len(p) >= MIN_QUOTE_CHARS]
    if pieces and all(any(p in line for line in lines) for p in pieces):
        return True
    m = _FIELD_QUOTE.match(q)
    if m:
        key, val = m.group(1), float(m.group(2).replace(",", "").replace("−", "-"))
        for i in items:
            fields = numeric_fields_of(i)
            if key in fields and check_number(_quoted(val, ""), {key: fields[key]}, [], tol).ok:
                return True
    return False


def score_analysis(a: ClaimAnalysis, status: ClaimStatus, as_of, tol: float = 1.0) -> ClaimSupport:
    """One claim's answer into a label (the rules of Prompt 7b, item 3):
      fact: grounded only with a quote that is really in the cited evidence ("none", an invented quote: unsupported);
      inference: follows "yes" is grounded; "needs_assumption" is ungrounded, unless the claim kind is assumption (then it is declared and left out of the share);
                 "no" (the conclusion does not follow from the facts, a wrong reading of the numbers) makes the whole claim unsupported.
      label: unsupported when any inference does not follow or nothing counted is grounded; supported when everything counted is grounded; partly otherwise."""
    kind = status.claim.kind
    rows: list[dict] = []
    counted = grounded = 0
    invalid = declared = 0
    for st in a.statements:
        if st.type == "fact":
            ok = quote_found(st.evidence, status.shown_items, as_of, tol)
            why = "" if ok else ("no quote" if _norm(st.evidence.strip(_QUOTE_EDGES)) in NONE_QUOTES else "the quote is not in the cited evidence")
            rows.append({"text": st.text, "type": "fact", "evidence": st.evidence, "grounded": ok, "counted": True, "note": why})
            counted += 1
            grounded += int(ok)
        elif st.follows == "yes":
            rows.append({"text": st.text, "type": "inference", "evidence": st.evidence, "follows": "yes", "grounded": True, "counted": True, "note": ""})
            counted += 1
            grounded += 1
        elif st.follows == "no":
            rows.append({"text": st.text, "type": "inference", "evidence": st.evidence, "follows": "no", "grounded": False, "counted": True,
                         "note": "does not follow from the stated facts"})
            counted += 1
            invalid += 1
        elif kind == "assumption":
            rows.append({"text": st.text, "type": "inference", "evidence": st.evidence, "follows": "needs_assumption", "grounded": False, "counted": False,
                         "note": "declared assumption (left out of the share)"})
            declared += 1
        else:
            rows.append({"text": st.text, "type": "inference", "evidence": st.evidence, "follows": "needs_assumption", "grounded": False, "counted": True,
                         "note": "needs an assumption the evidence does not state"})
            counted += 1
    if invalid or (counted and grounded == 0):
        label: Support = "unsupported"
    elif counted == grounded and counted > 0:
        label = "supported"
    else:
        label = "partly"                                                    # includes a claim whose every statement is a declared assumption
    bad = [f"{r['text'][:70]} ({r['note']})" for r in rows if r["counted"] and not r["grounded"]]
    reason = f"{grounded} of {counted} statements grounded" + (f"; {declared} declared assumption(s)" if declared else "") + ("; " + "; ".join(bad) if bad else "")
    return ClaimSupport(claim_id=a.claim_id, support=label, reason=reason[:MAX_REASON * 3], informative=any(s.type == "inference" for s in a.statements) or kind == "assumption",
                        counted=counted, grounded=grounded, statements=rows)


def support_rows(statuses: list[ClaimStatus]) -> list[ClaimStatus]:
    """The claims worth asking the model about: not assumptions, and with at least one shown cited item (the rest are already 0 at L0)."""
    return [s for s in statuses if not s.assumption and s.shown_items]


def support_prompt(ctx: DebateContext, rows: list[ClaimStatus]) -> str:
    items: dict[str, EvidenceItem] = {}
    for s in rows:
        for i in s.shown_items:
            items.setdefault(i.id, i)
    parts = [f"TICKER: {ctx.ticker} (PSX). AS OF: {ctx.as_of.isoformat()} (after the close; nothing later is known). HORIZON: {ctx.horizon_days} trading days.", "",
             "EVIDENCE (each line is [id] date | kind | source | text):"]
    parts += [render_line(i, ctx.as_of) for i in items.values()]
    parts += ["", "CLAIMS (each cites the ids in brackets; analyse each against those items only):"]
    for s in rows:
        parts.append(f"{s.claim.id} [cites {', '.join(i.id for i in s.shown_items)}]: {s.claim.text}")
    parts += ["", f"Answer for every one of these claim ids: {', '.join(s.claim.id for s in rows)}. Reply with the JSON object now."]
    return "\n".join(parts)


def l1_key(s: ClaimStatus) -> tuple:
    return (s.claim.id, s.claim.text, tuple(i.id for i in s.shown_items))


def claim_support_check(llm: LLM, ctx: DebateContext, rows: list[ClaimStatus], step: str = "claim_support",
                        tol: float = 1.0) -> tuple[dict[str, ClaimSupport], CallRecord]:
    """One model call for all `rows`. Returns the derived result by claim id (a missing or duplicated id is left out, so it is reported as not answered)
    and the call record (whose `parsed` is the model's raw analysis)."""
    t = support_template()
    user = support_prompt(ctx, rows)
    started = time.perf_counter()
    try:
        res = llm.complete_json_with_meta(t.system, user, ClaimAnalysisBatch)
    except Exception as exc:                        # noqa: BLE001 - the layer reports a failed check, it never breaks the run
        raws = list(getattr(exc, "raw_outputs", []) or [])
        rec = CallRecord(step=step, model=getattr(exc, "model", "") or getattr(llm, "model", ""), error=str(exc), raw_outputs=raws, attempts=len(raws),
                         prompt_tokens=getattr(exc, "prompt_tokens", None), completion_tokens=getattr(exc, "completion_tokens", None),
                         latency_ms=round((time.perf_counter() - started) * 1000, 1))
        raise SupportCallFailed(str(exc), rec) from exc
    m = res.meta
    rec = CallRecord(step=step, model=m.model, prompt_tokens=m.prompt_tokens, completion_tokens=m.completion_tokens, latency_ms=m.latency_ms, attempts=m.attempts,
                     cached=m.cached, raw_outputs=[m.raw_text] if m.raw_text else [], parsed=res.parsed.model_dump(mode="json"))
    by_id = {s.claim.id: s for s in rows}
    seen: dict[str, ClaimAnalysis] = {}
    dupes: set[str] = set()
    for a in res.parsed.claims:
        if a.claim_id not in by_id:
            continue
        if a.claim_id in seen:
            dupes.add(a.claim_id)
        seen[a.claim_id] = a
    for d in dupes:
        seen.pop(d, None)
    return {cid: score_analysis(a, by_id[cid], ctx.as_of, tol) for cid, a in seen.items()}, rec


class SupportCallFailed(Exception):
    def __init__(self, message: str, record: CallRecord):
        super().__init__(message)
        self.record = record


# --- the check -----------------------------------------------------------------------------------

def informative_sets(statuses: list[ClaimStatus], informative: dict[str, bool]) -> dict[str, bool | None]:
    """Per side: True when at least one of its claims draws an inference, False when it has claims and none does, None when it has no claim."""
    out: dict[str, bool | None] = {}
    for role in ("bull", "bear"):
        mine = [s for s in statuses if s.role == role]
        out[role] = any(informative[s.claim.id] for s in mine) if mine else None
    return out


def grounding_check(ctx: DebateContext, arguments: list[AgentArgument], decision: JudgeDecision, settings: Settings, level: str,
                    llm: LLM | None = None, store=None, l1_cache: dict | None = None) -> tuple[CheckResult, list[ClaimStatus], dict[str, Support]]:
    """Returns the check, the per-claim L0 statuses (the alignment check uses them) and the final per-claim support (L0 and L1 combined: an L0 fault is
    `unsupported`). `l1_cache` (key -> ClaimSupport) is reused across a re-check, so unchanged claims are not asked twice."""
    started = time.perf_counter()
    statuses = claim_statuses(ctx, arguments, settings, store)
    judge_issues = judge_grounding(ctx, arguments, decision, settings)
    issues = [i for s in statuses for i in s.issues] + judge_issues
    rows: list[GroundingRow] = []
    l1: dict[str, ClaimSupport] = {}
    final: dict[str, Support] = {}
    calls, pt, ct, method = 0, 0, 0, "deterministic"
    record: CallRecord | None = None
    unavailable: str | None = None
    if level_rank(level) >= 1:
        if llm is None:
            unavailable = "L1 asked for but no model was given"
        else:
            ask = support_rows(statuses)
            cached = {s.claim.id: l1_cache[l1_key(s)] for s in ask if l1_cache is not None and l1_key(s) in l1_cache}
            todo = [s for s in ask if s.claim.id not in cached]
            l1.update(cached)
            if todo:
                try:
                    answers, record = claim_support_check(llm, ctx, todo, tol=settings.faith_number_tolerance_pct)
                    l1.update(answers)
                    if l1_cache is not None:
                        for s in todo:
                            if s.claim.id in answers:
                                l1_cache[l1_key(s)] = answers[s.claim.id]
                except SupportCallFailed as exc:
                    record = exc.record
                    unavailable = f"the claim-support call failed: {exc}"
                calls, pt, ct = 1, record.prompt_tokens or 0, record.completion_tokens or 0
            method = "mixed"
            for s in ask:
                if s.claim.id not in l1 and unavailable is None:
                    issues.append(Issue(check=CHECK, code="l1_unanswered", role=s.role, claim_id=s.claim.id, method="model_judged",
                                        reason="the claim-support check gave no (or more than one) answer for this claim; L0 alone counts"))
    informative: dict[str, bool] = {}
    for s in statuses:
        v = l1.get(s.claim.id)
        l0 = 1.0 if s.l0_ok else 0.0
        l1v = SUPPORT_VALUE[v.support] if v else None
        score = min(l0, l1v) if l1v is not None else l0
        informative[s.claim.id] = v.informative if v is not None else s.has_inference_cue
        if v and v.support != "supported":
            issues.append(Issue(check=CHECK, code=f"l1_{v.support}", role=s.role, claim_id=s.claim.id, method="model_judged",
                                severity="fail" if v.support == "unsupported" else "note", reason=f"model-judged {v.support}: {v.reason}"))
        if score >= 1.0 and not informative[s.claim.id]:
            issues.append(Issue(check=CHECK, code="grounded_uninformative", role=s.role, claim_id=s.claim.id, severity="note",
                                method="model_judged" if v is not None else "deterministic",
                                reason="grounded but uninformative: the claim restates numbers and draws no conclusion; it is left out of the score"))
        rows.append(GroundingRow(claim_id=s.claim.id, role=s.role, kind=s.claim.kind, l0_ok=s.l0_ok, l1=v.support if v else None,
                                 l1_reason=v.reason if v else None, score=score, informative=informative[s.claim.id],
                                 l1_share=round(v.grounded / v.counted, 4) if v and v.counted else None))
        final[s.claim.id] = "supported" if score >= 1 else ("partly" if score > 0 else "unsupported")
    judge_ok = not any(i.severity == "fail" for i in judge_issues)
    judge_row = GroundingRow(claim_id="judge", role="judge", kind="decision", l0_ok=judge_ok, score=1.0 if judge_ok else 0.0)
    excluded = [r.claim_id for r in rows if r.score >= 1.0 and r.informative is False and r.claim_id in l1]
    counted_rows = [r for r in rows if r.claim_id not in excluded] + [judge_row]      # grounded-but-uninformative claims (as judged at L1) do not pad the mean
    score = sum(r.score for r in counted_rows) / len(counted_rows)
    rows.append(judge_row)
    sets = informative_sets(statuses, informative)
    silent = [role for role, v in sets.items() if v is False]
    role_counts = {k: sum(1 for s in statuses for r in s.roles if r.status == k) for k in ("verified", "mismatch", "unverifiable", "unknown")}
    fails_first = sorted(issues, key=lambda i: (i.severity != "fail", i.role, i.claim_id or ""))
    details = {"rows": [r.model_dump() for r in rows], "claims": len(statuses), "assumptions": sum(1 for s in statuses if s.assumption),
               "l1_asked": len(support_rows(statuses)) if level_rank(level) >= 1 else 0, "l1_answered": len(l1), "l1_unavailable": unavailable,
               "number_roles": role_counts,
               "informative": {"bull": sets["bull"], "bear": sets["bear"], "all": not silent,
                               "uninformative_claims": [r.claim_id for r in rows if r.score >= 1.0 and r.informative is False],
                               "excluded_from_score": excluded,
                               "method": "model_judged" if l1 else "deterministic",
                               "note": ("no inference, only restated numbers: " + " and ".join(silent) + " side" + ("s" if len(silent) > 1 else "")) if silent else None}}
    if record is not None:
        details["call"] = record.model_dump()
    check = CheckResult(name=CHECK, score=round(score, 4), available=True, level="L0" if level_rank(level) == 0 else "L1", method=method, definition=DEFINITION,
                        reason_unavailable=None, below_min=score < settings.faith_grounding_min, issues=fails_first, details=details, calls=calls,
                        prompt_tokens=pt, completion_tokens=ct, seconds=round(time.perf_counter() - started, 3))
    if unavailable and level_rank(level) >= 1:
        check.details["note"] = f"L1 did not run ({unavailable}); the score is the L0 share"
        check.method = "deterministic"
    return check, statuses, final
