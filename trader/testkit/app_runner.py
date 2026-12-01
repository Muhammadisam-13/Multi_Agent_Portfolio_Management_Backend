"""Run the app's debate for every question and write the answers in the testkit's answer schema.

    python -m testkit.app_runner --llm configured --runs 3 [--level L0|L1|L2] [--ids Q01 Q02] [--max-debates N]   # real model from backend/.env
    python -m testkit.app_runner --llm dryrun --out testkit/_dryrun                                                 # scripted stand-in, scratch folder

One debate gives two answers: **app-plain** (what the plain bull / bear / judge debate decided) and **app-faithful** (after the faithfulness layer); the same
run stores both, so the second costs nothing. The question text is the one the chats get. Re-runs must not be answered from the LLM cache (that would make the
agreement across re-runs 100 % for free), so the real model is built with `use_cache=False`. The runner is **resumable**: a (question, run) whose two answers
already exist is skipped, and it stops cleanly (nothing written for the failed pair) when the daily token budget, a rate limit or the provider ends the day.
It never opens outcomes.jsonl and never writes a stand-in model's answers into `testkit/responses/`.
"""

import argparse
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from app.agents.debate import DebateInputError, build_debate_context, run_debate
from app.agents.schemas import DebateRun
from app.core.config import Settings, get_settings
from app.evidence.store import EvidenceStore, EvidenceStoreError
from app.faithfulness.pipeline import apply_layer
from app.llm import get_llm
from app.llm.base import LLM, LLMUnavailable
from testkit.schema import RESPONSES, Answer, AnswerClaim, Question, answer_path, load_questions, save_answer, sha256_text

APP_SOURCES = ("app-plain", "app-faithful")
STOP_KINDS = {"quota_exhausted", "rate_limited", "provider_unreachable", "auth_error", "unavailable", "model_not_found"}   # end the day, record nothing


def make_real_llm(settings: Settings) -> LLM:
    """The configured model with the answer cache OFF (re-runs must be real re-asks) and the debate's answer size."""
    return get_llm(settings.model_copy(update={"llm_max_output_tokens": settings.debate_max_output_tokens}), use_cache=False)


def cited_date(ids: list[str], store: EvidenceStore | None, as_of) -> date | None:
    """The date the cited evidence is about: the shared date of the cited items, else the newest. Chats are asked to date every claim; the app's claims carry
    the dates of what they cite, so a missing date cannot tell the two apart (in the checker or on the blind sheet)."""
    if store is None:
        return None
    days = [it.date for it in (store.get(i, as_of) for i in ids) if it is not None]
    return max(days) if days else None


def app_claims(run: DebateRun, store: EvidenceStore | None = None) -> list[AnswerClaim]:
    """The claims the judge did not reject, from both sides and the rebuttals; every claim when there is no verdict. Source = the evidence ids it cites."""
    verdict = {v.claim_id: v.verdict for v in (run.judge.claim_verdicts if run.judge else [])}
    out: list[AnswerClaim] = []
    for arg in (run.bull, run.bear, run.bull_rebuttal, run.bear_rebuttal):
        for c in (arg.claims if arg else []):
            if verdict.get(c.id) == "rejected":
                continue
            out.append(AnswerClaim(text=c.text[:700], source=", ".join(c.evidence_ids)[:400], fact_date=cited_date(c.evidence_ids, store, run.as_of)))
    return out[:12]


def models_used(run: DebateRun) -> tuple[str, list[str]]:
    """The model name to record: every model that actually answered a step (a fallback is not hidden behind the primary), and the models fallen back from."""
    names = [s.model for s in run.steps if s.model] + [c.model for c in (run.faithfulness.calls if run.faithfulness else []) if c.model]
    used = sorted(set(names)) or ([run.model] if run.model else ["unknown"])
    fell = sorted({m for s in run.steps for m in s.fallback_from})
    return f"{run.provider}:{'+'.join(used)}", fell


def degraded_reason(run: DebateRun, level: str) -> str | None:
    """Why the faithfulness layer did NOT do what the level promised (a call failed, L1 did not run, the retry or L2 was skipped for budget), else None.
    Such an answer is never saved: files are never overwritten, so a degraded `app-faithful` would stay in the data for good; the runner stops and the pair is run again later."""
    rep = run.faithfulness
    if rep is None:
        return "the faithfulness layer did not run"
    if rep.error:
        return f"the layer failed: {rep.error}"
    failed = [c for c in rep.calls if c.error]
    if failed:
        return f"a layer call failed ({failed[0].step}): {failed[0].error}"
    g = rep.check("grounding")
    if level in ("L1", "L2") and g is not None and "L1 did not run" in str(g.details.get("note", "")):
        return f"the L1 check did not run: {g.details.get('note')}"
    if rep.retry is not None and rep.retry.outcome.startswith("skipped"):
        return f"the retry was skipped: {rep.retry.outcome}"
    if level == "L2" and rep.token_guard and rep.token_guard.get("l2_started") is False:
        return f"L2 was not started: {rep.token_guard.get('l2_note')}"
    return None


def answer_from_run(run: DebateRun, q: Question, source: str, run_no: int, now: datetime, store: EvidenceStore | None = None) -> Answer:
    model_name, fell_from = models_used(run)
    base = dict(question_id=q.id, source=source, run=run_no, model_name=model_name, asked_at_utc=now, web_search=None, plan="",
                prompt_sha256=sha256_text(q.question))
    pred = run.final_prediction if source == "app-faithful" and run.final_prediction is not None else run.prediction
    if run.status != "ok" or pred is None:
        return Answer(**base, status="unparseable", raw_text=run.error or "the debate failed", problem=f"debate failed at {run.failed_step}: [{run.error_kind}]")
    rep = run.faithfulness
    extra = {"run_id": run.run_id, "snapshot": run.snapshot, "tokens": run.tokens, "bundle_hash": run.bundle_hash, "flags": run.flags,
             "fallback_from": fell_from, "faith_level": rep.level if rep else None, "faith_composite": rep.composite if rep else None, "contested": rep.contested if rep else None,
             "note": "claims are the original debate's claims the judge did not reject; a retried case of the faithfulness layer is not used here"}
    return Answer(**base, direction=pred.direction, abstained=pred.abstained, confidence=pred.confidence, expected_move_pct=pred.expected_move_pct,
                  claims=app_claims(run, store), extra=extra)


def run_all(store: EvidenceStore, questions: list[Question], llm: LLM, settings: Settings, out_dir: Path, runs: int = 3, level: str = "L1",
            max_debates: int | None = None, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc), log=print) -> dict:
    done = skipped = failed = 0
    stopped: str | None = None
    for run_no in range(1, runs + 1):
        for q in questions:
            if all(answer_path(out_dir, s, q.id, run_no).exists() for s in APP_SOURCES):
                skipped += 1
                continue
            if max_debates is not None and done >= max_debates:
                stopped = f"stopped after --max-debates {max_debates}"
                break
            try:
                ctx = build_debate_context(store, q.ticker, q.as_of, q.horizon_days, settings, q.question)
            except DebateInputError as exc:
                raise SystemExit(f"{q.id}: cannot build the debate context: {exc}")
            run = run_debate(q.ticker, q.as_of, q.horizon_days, llm, settings, store, q.question, None, ctx=ctx)
            if run.status == "failed" and run.error_kind in STOP_KINDS:
                stopped = f"{q.id} run {run_no}: {run.error}"
                break
            if run.status == "ok":
                apply_layer(run, ctx, llm, settings, level, store)       # type: ignore[arg-type]
                why = degraded_reason(run, level)
                if why:
                    stopped = f"{q.id} run {run_no}: not saved, {why}"
                    break
            t = now()
            for s in APP_SOURCES:
                save_answer(out_dir, answer_from_run(run, q, s, run_no, t, store))
            failed += run.status == "failed"
            done += 1
            final = (run.final_prediction or run.prediction) if run.prediction else None
            log(f"{q.id} run {run_no}: {run.status}  plain {run.prediction.direction if run.prediction else '-'} / final {final.direction if final else '-'}  {run.tokens:,} tokens")
        if stopped:
            break
    return {"debates_run": done, "skipped_existing": skipped, "failed_debates": failed, "stopped": stopped}


def main(argv=None, settings: Settings | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--llm", choices=("configured", "dryrun"), required=True,
                   help="configured = LLM_PROVIDER of backend/.env (a REAL model, costs free-tier tokens); dryrun = scripted stand-in")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--level", choices=("L0", "L1", "L2"), default=None, help="faithfulness level (default FAITH_LEVEL; dryrun uses L0)")
    p.add_argument("--ids", nargs="*", default=None)
    p.add_argument("--max-debates", type=int, default=None)
    p.add_argument("--out", type=Path, default=None)
    p.add_argument("--snapshot", default=None, help="snapshot name (default: the one recorded in questions.jsonl)")
    a = p.parse_args(argv)
    settings = settings or get_settings()
    qs = list(load_questions().values())
    if a.ids:
        qs = [q for q in qs if q.id in set(a.ids)]
    out = (a.out or (RESPONSES if a.llm == "configured" else RESPONSES.parent / "_dryrun")).resolve()
    if a.llm == "dryrun" and out == RESPONSES.resolve():
        print("refusing: a stand-in model's answers must not be written into testkit/responses/", file=sys.stderr)
        return 2
    snap = a.snapshot or qs[0].snapshot
    try:
        store = EvidenceStore.load(settings.model_copy(update={"snapshot_name": snap}))
        if a.llm == "dryrun":
            from testkit.dryrun import ScriptedDebateLLM
            llm, level = ScriptedDebateLLM(), "L0"
        else:
            llm, level = make_real_llm(settings), a.level or settings.faith_level
    except (EvidenceStoreError, LLMUnavailable) as exc:
        print(f"cannot start: {exc}", file=sys.stderr)
        return 2
    if str(store.manifest.get("items_sha256", "")) != qs[0].snapshot_items_sha256:
        print("refusing: the snapshot's items_sha256 differs from the one in questions.jsonl (the questions were made on another snapshot)", file=sys.stderr)
        return 2
    res = run_all(store, qs, llm, settings, out, a.runs, level, a.max_debates)
    print(res)
    return 0 if not res["stopped"] else 3


if __name__ == "__main__":
    sys.exit(main())
