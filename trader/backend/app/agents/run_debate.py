"""Run one debate from the command line (Prompt 6, Prompt 7).

    python -m app.agents.run_debate --ticker OGDC --as-of 2026-10-30 --horizon 2 [--rounds 2] [--question "..."] [--no-save] [--plain] [--level L0|L1|L2]

Prints the bundle and context size, each agent's claims, the judge's verdicts, the plain prediction, tokens and seconds, the flags and, unless `--plain`, the
faithfulness report with the final prediction. Uses the model in backend/.env (LLM_PROVIDER, LLM_MODEL) with DEBATE_MAX_OUTPUT_TOKENS as the answer size, the
snapshot SNAPSHOT_NAME names, and stores the run in the database. A real model is called: this is not part of the tests.
"""

import argparse
import sys
from datetime import date

from app.agents.debate import DebateInputError, build_debate_context, run_debate
from app.agents.schemas import AgentArgument, DebateRun
from app.agents.storage import DebateRepository
from app.core.config import Settings, get_settings
from app.db import make_engine
from app.evidence.store import EvidenceStore, EvidenceStoreError
from app.faithfulness.pipeline import apply_layer
from app.faithfulness.report import render_report
from app.llm import get_llm
from app.llm.base import LLM, LLMUnavailable

WARNING = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."


def _arg(a: AgentArgument | None, title: str) -> list[str]:
    if a is None:
        return [f"{title}: (none)"]
    out = [f"{title}  confidence {a.confidence:.2f}", f"  stance: {a.stance}"]
    for c in a.claims:
        out.append(f"  {c.id} [{c.kind}] {c.text}")
        out.append(f"       cites: {', '.join(c.evidence_ids) or 'NOTHING'}" + (f" | answers {', '.join(c.rebuts)}" if c.rebuts else ""))
        for n in c.numbers_used:
            out.append(f"       number: {n.value:g} {n.unit} from {n.item_id}")
    for r in a.key_risks:
        out.append(f"  risk: {r}")
    return out


def report(run: DebateRun, ctx=None) -> str:
    L = [f"run {run.run_id}  {run.ticker} as of {run.as_of}  horizon {run.horizon_days} trading days  rounds {run.rounds}  status {run.status}",
         f"model {run.provider}:{run.model}  snapshot {run.snapshot}  fingerprint {run.store_fingerprint}"]
    if ctx is not None:
        L.append(f"bundle: {len(ctx.bundle.items)} items; shown to the agents: {len(ctx.selection.selected)} items, {ctx.selection.used_tokens} of {ctx.selection.budget_tokens} "
                 f"estimated tokens, {len(ctx.selection.dropped)} dropped {ctx.selection.dropped_by_kind()}")
    L.append("context ids: " + ", ".join(run.context_ids))
    L += [""] + _arg(run.bull, "BULL") + [""] + _arg(run.bear, "BEAR")
    if run.rounds >= 2:
        L += [""] + _arg(run.bull_rebuttal, "BULL REBUTTAL") + [""] + _arg(run.bear_rebuttal, "BEAR REBUTTAL")
    if run.judge:
        j = run.judge
        L += ["", f"JUDGE  direction {j.direction}  abstain {j.abstain}  expected {j.expected_move_pct:+.2f}%  range {j.range_low_pct:+.2f}% to {j.range_high_pct:+.2f}%  "
                  f"confidence {j.confidence:.2f}  bull {j.bull_score:g}  bear {j.bear_score:g}"]
        for v in j.claim_verdicts:
            L.append(f"  {v.claim_id}: {v.verdict}  ({', '.join(v.evidence_ids) or 'no ids'})  {v.reason}")
        L += [f"  decisive: {', '.join(j.decisive_evidence_ids) or 'none'}", f"  rationale: {j.rationale}", f"  would change my mind: {j.what_would_change_my_mind}"]
    if run.prediction:
        p = run.prediction
        L += ["", "PREDICTION  " + (f"HOLD: not enough reliable evidence (abstained), range {p.range_low_pct:+.2f}% to {p.range_high_pct:+.2f}%" if p.abstained else
              f"{p.direction}, expected {p.expected_move_pct:+.2f}% (range {p.range_low_pct:+.2f}% to {p.range_high_pct:+.2f}%), confidence {p.confidence:.2f}, before fees; "
              f"cited {', '.join(p.cited_ids)}")]
    if run.status == "failed":
        L += ["", f"FAILED at {run.failed_step}: [{run.error_kind}] {run.error}"]
    L += ["", f"flags: {run.flags or 'none'}", f"tokens {run.tokens:,} (prompt {run.prompt_tokens:,}, completion {run.completion_tokens:,}); attempts {run.attempts}; cache hits {run.cache_hits}; "
          f"{run.latency_ms / 1000:.1f} s"]
    if run.faithfulness is not None:
        L += ["", render_report(run.faithfulness)]
    L.append(WARNING)
    return "\n".join(L)


def main(argv=None, settings: Settings | None = None, llm: LLM | None = None, store: EvidenceStore | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ticker", required=True)
    p.add_argument("--as-of", type=date.fromisoformat, default=None, help="YYYY-MM-DD (default: the newest date of the snapshot)")
    p.add_argument("--horizon", type=int, choices=(1, 2, 5), required=True, help="trading days")
    p.add_argument("--rounds", type=int, choices=(1, 2), default=None, help="2 adds a rebuttal round (default DEBATE_ROUNDS)")
    p.add_argument("--question", default=None)
    p.add_argument("--no-save", action="store_true", help="do not store the run in the database")
    p.add_argument("--plain", action="store_true", help="the plain debate only, without the faithfulness layer")
    p.add_argument("--level", choices=("L0", "L1", "L2"), default=None, help="faithfulness level (default FAITH_LEVEL)")
    a = p.parse_args(argv)
    settings = settings or get_settings()
    try:
        store = store or EvidenceStore.load(settings)
        llm = llm or get_llm(settings.model_copy(update={"llm_max_output_tokens": settings.debate_max_output_tokens}))
    except (EvidenceStoreError, LLMUnavailable) as exc:
        print(f"cannot start: {exc}", file=sys.stderr)
        return 2
    try:
        ctx = build_debate_context(store, a.ticker, a.as_of, a.horizon, settings, a.question)
        run = run_debate(a.ticker, a.as_of, a.horizon, llm, settings, store, a.question, a.rounds, ctx=ctx)
    except DebateInputError as exc:
        print(f"cannot debate: {exc}", file=sys.stderr)
        return 2
    if not a.plain and run.status == "ok":
        apply_layer(run, ctx, llm, settings, a.level, store)
    if not a.no_save:
        DebateRepository(make_engine(settings)).save(run)
    print(report(run, ctx))
    return 0 if run.status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
