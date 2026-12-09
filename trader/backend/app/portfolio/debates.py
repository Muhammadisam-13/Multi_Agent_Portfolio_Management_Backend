"""Debates for a suggestion: a stored run first, the model only if needed and allowed (Prompt 8, D38).

`DebateSource.get(ticker, as_of, horizon, level)`:
  1. a stored run with status ok, the same ticker, as_of and horizon (never another horizon), a faithfulness report at the same level, the CURRENT
     bull / bear / judge template versions and, when an `evidence_key` is given (the API always gives one), the SAME EVIDENCE: the run's `bundle_hash`
     must equal the hash of the bundle the debate would read now. A run made on another snapshot whose bundle differs (demo-v3 vs demo-v5), or stored
     without a hash, is not reused, and the reason says so. A run made WITH a question (POST /debate with `question`) is never reused: its context was
     ranked for that question, and a suggestion runs the plain debate (no question). The newest matching run wins;
  2. only with SUGGEST_ACCEPT_OLDER_TEMPLATES (or `accept_older=True`): the same, made with older templates; the pick then says which versions it used;
  3. otherwise, when a model is given and model calls are allowed: the faithful debate (`run_faithful_debate`) is run and stored;
  4. otherwise: no debate ("no stored debate and model calls are off").
A failed model debate whose error is about the model (quota, rate limit, unreachable, key, model name) switches model calls off for the rest of the
suggestion (`stopped`), with the readable error and, for a quota, the reset time.

The run's `outcome` (set later by the outcome tracker) is never read here.
"""

from dataclasses import dataclass
from datetime import date
from typing import Callable

from app.agents.debate import DebateInputError, build_debate_context
from app.agents.schemas import DebateRun, JudgeDecision, prediction_from
from app.agents.storage import DebateRepository
from app.agents.templates import load_template
from app.core.config import Settings
from app.evidence.store import EvidenceStoreError
from app.faithfulness.pipeline import effective_direction, run_faithful_debate
from app.faithfulness.report import HOLD_REASON
from app.llm.base import LLM
from app.portfolio.schemas import DebateSummary
from app.schemas import Prediction

MODEL_ERRORS = {"quota_exhausted", "rate_limited", "provider_unreachable", "auth_error", "model_not_found", "unavailable"}


# (ticker, as_of, horizon) -> the bundle_hash a debate would record now; raises DebateInputError / EvidenceStoreError when it cannot be computed.
EvidenceKey = Callable[[str, date, int], str]


def bundle_key(store_factory, settings: Settings) -> EvidenceKey:
    """The evidence key from a store: the debate's own `build_debate_context(...).bundle_hash` (the same code that stamps a new run), so a stored run
    matches only when its bundle holds exactly the same items. The store is loaded on first use; each key is computed once per suggestion."""
    cache: dict[tuple, str] = {}

    def key(ticker: str, as_of: date, horizon: int) -> str:
        k = (ticker.strip().upper(), as_of, horizon)
        if k not in cache:
            store = store_factory() if store_factory else None
            if store is None:
                raise EvidenceStoreError("no evidence store is configured")
            cache[k] = build_debate_context(store, k[0], as_of, horizon, settings).bundle_hash
        return cache[k]
    return key


def current_templates() -> dict[str, str]:
    return {n: load_template(n).version for n in ("bull", "bear", "judge")}


class _Recording:
    """Delegates to the model and remembers the last exception (to read a quota's reset time)."""

    def __init__(self, llm: LLM):
        self._llm, self.last_error = llm, None
        self.calls = 0

    def __getattr__(self, name):
        return getattr(self._llm, name)

    def complete_json(self, system, user, schema):
        self.calls += 1
        try:
            return self._llm.complete_json(system, user, schema)
        except Exception as exc:
            self.last_error = exc
            raise

    def complete_json_with_meta(self, system, user, schema):
        self.calls += 1
        try:
            return self._llm.complete_json_with_meta(system, user, schema)
        except Exception as exc:
            self.last_error = exc
            raise


@dataclass
class Lookup:
    run: DebateRun | None
    source: str                    # stored | new | none
    reason: str
    template_note: str | None = None
    error_kind: str | None = None


def retried_prediction(run: DebateRun) -> Prediction | None:
    """The prediction of the KEPT retry, if the layer kept one: the 7b fields when present, else rebuilt from the stored judge call of the retry (runs
    stored before Prompt 7b keep the parsed answer of every call)."""
    rep = run.faithfulness
    if rep is None or rep.retry is None or rep.retry.kept != "retry":
        return None
    if rep.retried_prediction is not None:
        return rep.retried_prediction
    if rep.retry.prediction is not None:
        return rep.retry.prediction
    for call in reversed(rep.calls):
        if call.step in ("judge_after_retry", "judge_retry") and call.parsed:
            try:
                return prediction_from(JudgeDecision.model_validate(call.parsed), run.ticker, run.as_of, run.horizon_days)
            except ValueError:
                return None
    return None


def is_contested(run: DebateRun) -> bool:
    """Contested = the faithfulness layer kept a retry that decides another direction (up, down or hold) than the plain debate. Derived from the
    predictions, so a run stored before Prompt 7b (no `contested` field) is judged by the same rule as a new one."""
    rep, plain = run.faithfulness, run.plain_prediction or run.prediction
    if rep is not None and rep.contested:
        return True
    if rep is None or plain is None:
        return False
    kept = retried_prediction(run)
    if kept is not None:
        return effective_direction(kept) != effective_direction(plain)
    final = run.final_prediction                  # no kept retry on record: only a final CALL in another direction counts (a policy hold does not)
    return final is not None and effective_direction(final) != "hold" and effective_direction(final) != effective_direction(plain)


def summarize(lk: Lookup) -> DebateSummary:
    run = lk.run
    if run is None:
        return DebateSummary(source="none", reason=lk.reason)
    rep = run.faithfulness
    plain, final = run.plain_prediction or run.prediction, run.final_prediction
    contested = is_contested(run)
    rp = retried_prediction(run)
    retried = effective_direction(rp) if rp is not None else None
    line = None
    if rep is not None:
        line = (f"{rep.level}: composite {rep.composite:.2f} (weakest: {rep.weakest})" if rep.composite is not None else f"{rep.level}: no check available")
        if rep.retry_used and rep.retry is not None:
            line += f"; retried the {rep.retry.role}, kept the {rep.retry.kept}"
        if contested:
            line += "; contested (the plain and the re-checked debate disagree)"
    return DebateSummary(source=lk.source, run_id=run.run_id, reason=lk.reason, level=rep.level if rep else None,
                         template_versions={k: v.version for k, v in run.templates.items()}, template_note=lk.template_note,
                         plain_prediction=plain, final_prediction=final, plain_direction=effective_direction(plain) if plain else None,
                         retried_direction=retried, final_direction=effective_direction(final) if final else None, contested=contested,
                         composite=rep.composite if rep else None, weakest=rep.weakest if rep else None,
                         scores={n: (c.score if c.available else None) for n, c in rep.checks.items()} if rep else {},
                         faithfulness=line, link=f"/debate/{run.run_id}")


class DebateSource:
    def __init__(self, repo: DebateRepository, settings: Settings, llm: LLM | None = None, store_factory=None, stored_only: bool | None = None,
                 accept_older: bool | None = None, off_reason: str = "", evidence_key: EvidenceKey | None = None):
        self.repo, self.settings = repo, settings
        self.evidence_key = evidence_key                      # None: the evidence of a stored run is not checked (model-free unit tests, verify.py)
        self.not_reused: dict[tuple, str] = {}                # (ticker, as_of, horizon, level) -> why matching stored runs were not reused
        self.rejected_other_evidence = 0                      # stored runs skipped because their evidence differs from the current one
        self.rejected_question = 0                            # stored runs skipped because they were made with a question
        self.llm = _Recording(llm) if llm is not None else None
        self.store_factory = store_factory                    # () -> EvidenceStore, only needed for a new debate
        self.stored_only = settings.suggest_stored_only if stored_only is None else stored_only
        self.accept_older = settings.suggest_accept_older_templates if accept_older is None else accept_older
        self.stopped: str | None = None                       # why model calls were switched off during this suggestion
        self.stopped_kind: str | None = None
        self.resets_at: str | None = None
        self.model_runs = 0
        self.off_reason = off_reason                          # why there is no model (shown in the reason of a stock left without a debate)

    @property
    def model_calls(self) -> int:
        return self.llm.calls if self.llm is not None else 0

    def stored(self, ticker: str, as_of: date, horizon: int, level: str) -> Lookup | None:
        runs = [r for r in self.repo.list(ticker, limit=500)
                if r.status == "ok" and r.as_of == as_of and r.horizon_days == horizon and r.faithfulness is not None and r.faithfulness.level == level
                and r.final_prediction is not None]
        if not runs:
            return None
        k = (ticker, as_of, horizon, level)
        notes: list[str] = []
        asked = [r for r in runs if (r.question or "").strip()]
        if asked:
            self.rejected_question += len(asked)
            notes.append(f"{len(asked)} stored run(s) not used: made with a question, so their evidence was ranked for that question; a suggestion "
                         f"uses only the plain debate (no question)")
            runs = [r for r in runs if r not in asked]
        if runs and self.evidence_key is not None:
            try:
                expected = self.evidence_key(ticker, as_of, horizon)
            except (DebateInputError, EvidenceStoreError) as exc:
                notes.append(f"{len(runs)} stored run(s) not used: the current evidence could not be read to check them ({exc})")
                runs = []
            else:
                same = [r for r in runs if r.bundle_hash and r.bundle_hash == expected]
                other = [r for r in runs if r not in same]
                if other:
                    self.rejected_other_evidence += len(other)
                    snaps = ", ".join(sorted({r.snapshot or "unknown" for r in other}))
                    notes.append(f"{len(other)} stored run(s) not used: made on other evidence (snapshot {snaps}; their bundle differs from the current "
                                 f"one or has no hash)")
                runs = same
        if notes:
            self.not_reused[k] = "; ".join(notes)
        if not runs:
            return None
        now = current_templates()
        exact = [r for r in runs if {k: v.version for k, v in r.templates.items()} == now]
        pick = exact or (runs if self.accept_older else [])
        if not pick:
            return None
        run = max(pick, key=lambda r: (r.created_at, r.run_id))
        note = None
        if not exact:
            used = {k: v.version for k, v in run.templates.items()}
            note = (f"stored run made with older prompt templates ({', '.join(f'{k} {v}' for k, v in sorted(used.items()))}); the current ones are "
                    f"{', '.join(f'{k} {v}' for k, v in sorted(now.items()))}. Used because older templates were allowed for this suggestion.")
        return Lookup(run, "stored", f"stored debate run {run.run_id} ({run.created_at:%Y-%m-%d %H:%M} UTC)", note)

    def get(self, ticker: str, as_of: date, horizon: int, level: str) -> Lookup:
        hit = self.stored(ticker, as_of, horizon, level)
        if hit is not None:
            return hit
        skipped = self.not_reused.get((ticker, as_of, horizon, level))
        if self.llm is None or self.stored_only:
            why = self.off_reason or ("SUGGEST_STORED_ONLY is set" if self.stored_only else "no model is configured")
            return Lookup(None, "none", f"no stored debate for {ticker} as of {as_of} at {horizon} days and level {level}, and model calls are off ({why})"
                          + (f"; {skipped}" if skipped else ""))
        if self.stopped:
            return Lookup(None, "none", f"not debated: model calls were stopped earlier in this suggestion ({self.stopped})", error_kind=self.stopped_kind)
        try:
            store = self.store_factory() if self.store_factory else None
            if store is None:
                return Lookup(None, "none", "no evidence store to debate from")
            run = run_faithful_debate(ticker, as_of, horizon, self.llm, self.settings, store, level=level)
        except DebateInputError as exc:
            return Lookup(None, "none", f"cannot be debated: {exc}")
        self.model_runs += 1
        self.repo.save(run)
        if run.status != "ok":
            if run.error_kind in MODEL_ERRORS:
                self.stopped, self.stopped_kind = run.error or run.error_kind, run.error_kind
                self.resets_at = getattr(self.llm.last_error, "resets_at", None) or None
            return Lookup(None, "none", f"the debate failed ({run.error_kind}): {run.error}; run {run.run_id} is stored", error_kind=run.error_kind)
        return Lookup(run, "new", f"new debate run {run.run_id}" + (f"; {skipped}" if skipped else ""))


def hold_text() -> str:
    return HOLD_REASON
