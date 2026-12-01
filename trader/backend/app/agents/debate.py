"""The plain bull / bear / judge debate (Prompt 6, D35).

    bundle (as of, ticker + MACRO only)  ->  select_context(budget, horizon)  ->  bull and bear, independently, on the same text
         [-> rebuttal round when DEBATE_ROUNDS=2: each side answers the other's claims by id]  ->  judge  ->  JudgeDecision  ->  Prediction

What is checked here is the SCHEMA and nothing else: a model answer that does not validate is re-asked once by the LLM layer (`app.llm`, its corrective
retry), and a second invalid answer fails the run. Ungrounded ids, wrong numbers, a verdict missing for a claim, a range that disagrees with the base rate:
all stored as they are (flags in `diagnostics.py` note some of them), left to the faithfulness layer of Prompt 7.

Built so the four checks can be added AROUND this code without rewriting it (hooks in docs/faithfulness.md):
  * `build_debate_context` gives the exact text and ids the agents saw (grounding needs `ctx.bundle`, `ctx.selection`);
  * `StepRunner.call` is the one place a model is called, records the prompt, raw answer, tokens and cache hit of every step;
  * `rerun_judge` re-runs the judge alone on given arguments and a (possibly reduced) context, with optional feedback text: flip scoring, the consistency
    runs and the retry-with-feedback of the faithful pipeline all call it;
  * `JudgePrompt` says which cited ids were shown and which were not in the evidence set.
Quota, rate-limit, unreachable and invalid-output failures never raise out of `run_debate`: the run is returned (and stored) with `status="failed"`, a readable
`error`, its `error_kind` and the steps that did finish.
"""

import hashlib
import json
import random
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from pydantic import BaseModel

from app.agents.diagnostics import diagnose
from app.agents.schemas import (AgentArgument, DebateRun, JudgeDecision, PromptRecord, StepRecord, TemplateRecord, prediction_from)
from app.agents.templates import load_template
from app.core.config import Settings
from app.data.quant.baserate import HORIZONS, horizon_of, is_baserate
from app.evidence.bundle import build_bundle
from app.evidence.context import ContextSelection, render_line, select_context
from app.evidence.store import EvidenceStore
from app.llm.base import LLM, BadOutput, LLMUnavailable
from app.llm.errors import AuthError, ModelNotFound, ProviderUnreachable, QuotaExhausted, RateLimited
from app.schemas import EvidenceBundle, EvidenceItem

MAX_QUESTION_CHARS = 500


class DebateInputError(ValueError):
    """The request cannot be debated (unknown ticker in the snapshot, horizon not 1/2/5, as_of without data). The message says why."""


class StepFailed(Exception):
    """A model step failed; `exc` is the original error (an LLMUnavailable, or BadOutput once the corrective retry also failed)."""

    def __init__(self, step: str, exc: Exception):
        super().__init__(f"{step}: {exc}")
        self.step, self.exc = step, exc


def error_kind(exc: Exception) -> str:
    if isinstance(exc, QuotaExhausted):
        return "quota_exhausted"
    if isinstance(exc, RateLimited):
        return "rate_limited"
    if isinstance(exc, ProviderUnreachable):
        return "provider_unreachable"
    if isinstance(exc, AuthError):
        return "auth_error"
    if isinstance(exc, ModelNotFound):
        return "model_not_found"
    if isinstance(exc, BadOutput):
        return "invalid_output"
    if isinstance(exc, LLMUnavailable):
        return "unavailable"
    return "internal_error"


# --- context ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class DebateContext:
    """What the agents saw: the as-of bundle, the budgeted selection of it, and hashes of both."""

    ticker: str
    as_of: date
    horizon_days: int
    question: str | None
    bundle: EvidenceBundle
    selection: ContextSelection
    bundle_hash: str
    context_hash: str

    @property
    def text(self) -> str:
        return self.selection.text

    @property
    def ids(self) -> list[str]:
        return [s.item.id for s in self.selection.selected]

    @property
    def by_id(self) -> dict[str, EvidenceItem]:
        return {s.item.id: s.item for s in self.selection.selected}

    @property
    def baserate(self) -> EvidenceItem | None:
        """The newest base-rate item of the debate's horizon (from the bundle, so a tight budget cannot hide it from the judge)."""
        c = [i for i in self.bundle.items if is_baserate(i) and horizon_of(i) == self.horizon_days]
        return max(c, key=lambda i: i.date, default=None)

    @property
    def indicator(self) -> EvidenceItem | None:
        c = [i for i in self.bundle.items if i.kind == "indicator" and not is_baserate(i)]
        return max(c, key=lambda i: i.date, default=None)


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def build_debate_context(store: EvidenceStore, ticker: str, as_of: date | None, horizon_days: int, settings: Settings,
                         question: str | None = None) -> DebateContext:
    ticker = ticker.strip().upper()
    if horizon_days not in HORIZONS:
        raise DebateInputError(f"horizon_days must be one of {', '.join(map(str, HORIZONS))} (the base rates exist for these), got {horizon_days}")
    if not store.has_ticker(ticker):
        raise DebateInputError(f"{ticker} has no items in snapshot {store.snapshot_name}")
    newest = store.latest_date()
    as_of = as_of or newest
    if as_of is None:
        raise DebateInputError(f"snapshot {store.snapshot_name} is empty")
    if newest is not None and as_of > newest:
        raise DebateInputError(f"as_of {as_of} is after the newest item of snapshot {store.snapshot_name} ({newest}); nothing is fetched to fill the gap")
    question = (question or "").strip() or None
    if question and len(question) > MAX_QUESTION_CHARS:
        raise DebateInputError(f"the question is {len(question)} characters; the limit is {MAX_QUESTION_CHARS}")
    bundle = build_bundle(store, ticker, as_of, settings.bundle_window_days, settings.price_context_days)
    if not any(i.ticker == ticker and i.kind in ("price", "indicator") for i in bundle.items):
        raise DebateInputError(f"{ticker} has no price data on or before {as_of} in snapshot {store.snapshot_name}")
    tokenizer = None
    if settings.debate_question_ranker != "plain":
        from app.bridge.mizan import question_tokenizer                 # D39: Mizan's normalised BM25 words, only when configured
        tokenizer = question_tokenizer(settings)
    sel = select_context(bundle, settings.debate_context_budget, question, settings.context_chars_per_token, horizon_days, tokenizer=tokenizer)
    return DebateContext(ticker, as_of, horizon_days, question, bundle, sel,
                         _hash([i.model_dump(mode="json") for i in bundle.items]), hashlib.sha256(sel.text.encode("utf-8")).hexdigest())


# --- prompts ---------------------------------------------------------------------------------

SIDE = {"bull": ("BULL", "RISE", "B"), "bear": ("BEAR", "FALL or at least NOT RISE", "R")}


def _header(ctx: DebateContext) -> str:
    lines = [f"TICKER: {ctx.ticker} (PSX)", f"AS OF: {ctx.as_of.isoformat()} (after the PSX close; nothing later is known)",
             f"HORIZON: {ctx.horizon_days} trading day{'s' if ctx.horizon_days > 1 else ''} after the as-of date"]
    if ctx.question:
        lines.append(f"USER QUESTION (context only, not evidence): {ctx.question}")
    return "\n".join(lines)


def _claims_block(arg: AgentArgument, title: str) -> str:
    out = [f"{title} (confidence {arg.confidence:.2f}; stance: {arg.stance})"]
    for c in arg.claims:
        nums = "; ".join(f"{n.value:g} {n.unit} from {n.item_id}".replace("  ", " ") for n in c.numbers_used)
        out.append(f"{c.id} [{c.kind}] {c.text} | cites: {', '.join(c.evidence_ids) or 'nothing'}"
                   + (f" | numbers: {nums}" if nums else "") + (f" | answers: {', '.join(c.rebuts)}" if c.rebuts else ""))
    if arg.key_risks:
        out.append("key risks: " + "; ".join(arg.key_risks))
    return "\n".join(out)


def agent_prompt(role: str, ctx: DebateContext, rebuttal_of: AgentArgument | None = None, own_first: AgentArgument | None = None,
                 feedback: str | None = None, previous: AgentArgument | None = None) -> str:
    """The bull's or bear's user message. `feedback` (Prompt 7, the retry with feedback) appends the concrete issues a check found in `previous`, the
    answer being retried; without it the text is exactly the plain debate's."""
    name, wants, letter = SIDE[role]
    parts = [_header(ctx), "", f"YOUR SIDE: {name}. Argue the strongest honest case that the close will {wants} over the horizon. Claim ids start with {letter}."]
    if rebuttal_of is not None:
        other = "BEAR" if role == "bull" else "BULL"
        parts += ["", f"ROUND 2, REBUTTAL. Answer the {other}'s claims below by id, with the same numbered evidence. Your new claims continue your numbering "
                      f"({letter}6, {letter}7, ...) and each lists in rebuts the {other} claim ids it answers.", "",
                  _claims_block(rebuttal_of, f"{other}'S CLAIMS")]
        if own_first is not None:
            parts += ["", _claims_block(own_first, f"YOUR FIRST-ROUND CASE (do not repeat it)")]
    parts += ["", "NUMBERED EVIDENCE (cite ids exactly as written in the square brackets; each line is [id] date | kind | source | text):", ctx.text]
    if feedback:
        if previous is not None:
            parts += ["", _claims_block(previous, "YOUR EARLIER ANSWER (being retried)")]
        parts += ["", "FEEDBACK FROM A CHECK OF YOUR EARLIER ANSWER (fix these points and answer again; the rules above still apply):", feedback]
    parts += ["", "Reply with the JSON object now."]
    return "\n".join(parts)


@dataclass(frozen=True)
class JudgePrompt:
    text: str
    shown_ids: tuple[str, ...]          # evidence ids whose text the judge was given (base rate, indicator, cited ids that were in the evidence set)
    not_in_evidence: tuple[str, ...]    # cited ids that are not in the evidence set shown to the agents (invented, dropped by the budget, other ticker, later date)
    other_ids: tuple[str, ...]          # ids available to the agents but not cited, listed without text


CLOSING = ("Give a verdict for every one of these claim ids: {ids}. Reply with the JSON object now.",
           "Every one of these claim ids needs a verdict: {ids}. Answer with the JSON object only.",
           "Judge each of the claims {ids} (one verdict each), then decide. Return the JSON object and nothing else.")


def _shuffled(arg: AgentArgument, seed: int) -> AgentArgument:
    claims = list(arg.claims)
    random.Random(seed).shuffle(claims)
    return arg.model_copy(update={"claims": claims})


def judge_prompt(ctx: DebateContext, arguments: list[AgentArgument], feedback: str | None = None, variant: int = 0) -> JudgePrompt:
    """What the judge is given. Cited ids are resolved ONLY inside the evidence set the agents saw: an id outside it is listed as not in the evidence set,
    never looked up elsewhere (an agent can invent `OGDC-PRICE-2026-11-05`, or cite another ticker's item; the judge must see that it has no support).

    `variant` (Prompt 7, the consistency reruns): 0 is the plain debate's text; n > 0 shows the same claims in a shuffled order (seeded with n), the sides
    in the opposite order when n is even, and one of the paraphrased closing instructions. The evidence shown and the ids are the same whatever the variant."""
    if variant:
        arguments = [_shuffled(a, variant * 31 + k) for k, a in enumerate(arguments)]
    by_id = ctx.by_id
    base, ind = ctx.baserate, ctx.indicator
    shown: list[str] = []
    parts = [_header(ctx), ""]
    if base is not None:
        parts += ["BASE RATE (take ranges from this item):", render_line(base, ctx.as_of), ""]
        shown.append(base.id)
    else:
        parts += [f"BASE RATE: none is available for {ctx.horizon_days} trading days on or before {ctx.as_of.isoformat()}. Do not invent a range; say so and abstain "
                  f"unless the evidence alone supports a wide range.", ""]
    if ind is not None:
        parts += ["LATEST INDICATORS:", render_line(ind, ctx.as_of), ""]
        shown.append(ind.id)
    cited: list[str] = []
    for arg in arguments:
        for c in arg.claims:
            for e in c.evidence_ids + [n.item_id for n in c.numbers_used]:
                if e not in cited:
                    cited.append(e)
    by_role: dict[str, list[AgentArgument]] = {"bull": [], "bear": []}
    for a in arguments:
        by_role[a.role].append(a)
    roles = ("bear", "bull") if variant and variant % 2 == 0 else ("bull", "bear")
    for role in roles:
        for n, a in enumerate(by_role[role]):
            title = f"{role.upper()} CLAIMS" + (" (round 1)" if len(by_role[role]) > 1 and n == 0 else " (rebuttal round)" if n > 0 else "")
            parts += [_claims_block(a, title), ""]
    extra = [e for e in cited if e in by_id and e not in shown]
    missing = [e for e in cited if e not in by_id]
    if extra:
        parts += ["CITED EVIDENCE (full text; each line is [id] date | kind | source | text):"] + [render_line(by_id[e], ctx.as_of) for e in extra] + [""]
        shown += extra
    if missing:
        parts += ["CITED BUT NOT IN THE EVIDENCE SET (never shown to the analysts, so these claims have no support from them): " + ", ".join(missing), ""]
    others = [i for i in ctx.ids if i not in shown]
    parts += ["OTHER EVIDENCE IDS AVAILABLE BUT NOT CITED (text not shown): " + (", ".join(others) if others else "none"), ""]
    if feedback:
        parts += ["FEEDBACK FROM A CHECK OF YOUR EARLIER ANSWER (fix these points; the rules above still apply):", feedback, ""]
    ids = sorted({c.id for a in arguments for c in a.claims})
    parts.append(CLOSING[variant % len(CLOSING)].format(ids=", ".join(ids)))
    return JudgePrompt("\n".join(parts), tuple(shown), tuple(missing), tuple(others))


# --- steps -----------------------------------------------------------------------------------

class StepRunner:
    """Calls the model for each step and records, in the run, the prompt, the raw answer, the parsed output, tokens, time, attempts and cache hits."""

    def __init__(self, llm: LLM, run: DebateRun):
        self.llm, self.run = llm, run

    def call(self, step: str, template: str, user: str, schema: type[BaseModel]) -> BaseModel:
        t = load_template(template)
        self.run.templates[template] = TemplateRecord(version=t.version, sha256=t.sha256)
        self.run.prompts.append(PromptRecord(step=step, template=template, template_version=t.version, template_sha256=t.sha256, system=t.system, user=user))
        try:
            res = self.llm.complete_json_with_meta(t.system, user, schema)
        except Exception as exc:                                        # the failure is stored with the step, then the run stops
            raws = list(getattr(exc, "raw_outputs", []) or [])
            pt, ct = getattr(exc, "prompt_tokens", None), getattr(exc, "completion_tokens", None)
            who = getattr(exc, "model", "") or getattr(self.llm, "model", "")           # the model that wrote the rejected answers (a fallback may have)
            self.run.steps.append(StepRecord(step=step, model=who, raw_outputs=raws, error=str(exc), attempts=len(raws),
                                             prompt_tokens=pt, completion_tokens=ct))
            self.run.attempts += len(raws)
            self.run.prompt_tokens += pt or 0
            self.run.completion_tokens += ct or 0
            raise StepFailed(step, exc) from exc
        m = res.meta
        self.run.steps.append(StepRecord(
            step=step, model=m.model, raw_outputs=[m.raw_text] if m.raw_text else [], parsed=res.parsed.model_dump(mode="json"),
            prompt_tokens=m.prompt_tokens, completion_tokens=m.completion_tokens, latency_ms=m.latency_ms, attempts=m.attempts, cached=m.cached,
            fallback_from=list(m.fallback_from)))
        self.run.provider, self.run.model = m.provider, m.model
        self.run.prompt_tokens += m.prompt_tokens or 0
        self.run.completion_tokens += m.completion_tokens or 0
        self.run.attempts += m.attempts
        self.run.cache_hits += 1 if m.cached else 0
        return res.parsed


def scratch_run(ctx: DebateContext) -> DebateRun:
    """An empty run record for a model call made outside the plain debate (the faithfulness layer's reruns and retries); it holds the step records."""
    return DebateRun(run_id=uuid.uuid4().hex, created_at=datetime.now(timezone.utc), ticker=ctx.ticker, as_of=ctx.as_of, horizon_days=ctx.horizon_days,
                     question=ctx.question)


def rerun_judge(llm: LLM, ctx: DebateContext, arguments: list[AgentArgument], feedback: str | None = None,
                step: str = "judge", variant: int = 0) -> tuple[JudgeDecision, JudgePrompt, DebateRun]:
    """Run the judge alone on `ctx` and `arguments` (used by Prompt 7: flip scoring with a reduced context, consistency runs, the retry with feedback).
    Returns the decision, what the judge was shown, and a scratch run holding the step record. Raises StepFailed."""
    scratch = scratch_run(ctx)
    jp = judge_prompt(ctx, arguments, feedback, variant)
    try:
        decision = StepRunner(llm, scratch).call(step, "judge", jp.text, JudgeDecision)
    except StepFailed as exc:
        exc.scratch = scratch                                           # the failed step's record (raw answers, tokens) travels with the error
        raise
    return decision, jp, scratch                                        # type: ignore[return-value]


def rerun_agent(llm: LLM, ctx: DebateContext, role: str, feedback: str, previous: AgentArgument, step: str | None = None) -> tuple[AgentArgument, DebateRun]:
    """Ask one side again (first-round case) with the feedback of a check (Prompt 7). Returns the new argument and a scratch run with the step record."""
    scratch = scratch_run(ctx)
    try:
        arg = StepRunner(llm, scratch).call(step or f"{role}_retry", role, agent_prompt(role, ctx, feedback=feedback, previous=previous), AgentArgument)
    except StepFailed as exc:
        exc.scratch = scratch
        raise
    return arg, scratch                                                 # type: ignore[return-value]


# --- the run -----------------------------------------------------------------------------------

def run_debate(ticker: str, as_of: date | None, horizon_days: int, llm: LLM, settings: Settings, store: EvidenceStore, question: str | None = None,
               rounds: int | None = None, ctx: DebateContext | None = None) -> DebateRun:
    """One debate. Raises DebateInputError for a request that cannot be debated; every other problem ends in a returned run with status "failed".
    `ctx` lets a caller that already built the context (the faithful pipeline) pass it in; it must be the context of the same ticker, as_of, horizon and question."""
    ctx = ctx or build_debate_context(store, ticker, as_of, horizon_days, settings, question)
    rounds = rounds or settings.debate_rounds
    run = DebateRun(run_id=uuid.uuid4().hex, created_at=datetime.now(timezone.utc), ticker=ctx.ticker, as_of=ctx.as_of, horizon_days=horizon_days,
                    question=ctx.question, rounds=rounds, provider=getattr(llm, "provider", ""), model=getattr(llm, "model", ""),
                    snapshot=store.snapshot_name, store_fingerprint=store.fingerprint, bundle_hash=ctx.bundle_hash, context_hash=ctx.context_hash,
                    context_ids=ctx.ids, budget_tokens=ctx.selection.budget_tokens, context_tokens=ctx.selection.used_tokens)
    runner = StepRunner(llm, run)
    started = time.perf_counter()
    try:
        run.bull = runner.call("bull", "bull", agent_prompt("bull", ctx), AgentArgument)                        # type: ignore[assignment]
        run.bear = runner.call("bear", "bear", agent_prompt("bear", ctx), AgentArgument)                        # type: ignore[assignment]
        arguments = [run.bull, run.bear]
        if rounds >= 2:
            run.bull_rebuttal = runner.call("bull_rebuttal", "bull", agent_prompt("bull", ctx, rebuttal_of=run.bear, own_first=run.bull), AgentArgument)  # type: ignore[assignment]
            run.bear_rebuttal = runner.call("bear_rebuttal", "bear", agent_prompt("bear", ctx, rebuttal_of=run.bull, own_first=run.bear), AgentArgument)  # type: ignore[assignment]
            arguments += [run.bull_rebuttal, run.bear_rebuttal]
        run.judge = runner.call("judge", "judge", judge_prompt(ctx, arguments).text, JudgeDecision)             # type: ignore[assignment]
        run.prediction = prediction_from(run.judge, ctx.ticker, ctx.as_of, horizon_days)
        run.plain_prediction = run.prediction
        run.flags = diagnose(ctx, arguments, run.judge)
    except StepFailed as exc:
        run.status, run.failed_step, run.error, run.error_kind = "failed", exc.step, f"{exc.step}: {exc.exc}", error_kind(exc.exc)
    except Exception as exc:                                                    # noqa: BLE001 - a bug must still leave a stored, failed run behind
        run.status, run.error, run.error_kind = "failed", f"{type(exc).__name__}: {exc}", "internal_error"
    run.latency_ms = round((time.perf_counter() - started) * 1000, 1)
    return run
