"""The hand-labelled claim sample against the L1 claim-support check (Prompt 7, step 8).

    python -m app.faithfulness.label_check [--labels tests/data/claim_labels.json] [--dry-run]

`tests/data/claim_labels.json` holds claims from stored real runs with a human label (supported / partly / unsupported) and a one-line reason. The script
rebuilds each run's context, renders the cited evidence exactly as the L1 check does, asks the model ONCE for all claims (one call, claim ids prefixed with the
run's first four hex digits so they stay unique) and prints the agreement: exact, and "within one step" (supported vs partly, partly vs unsupported).
The check is not tuned on this sample: the number is reported as it comes out. One real model call (not part of the tests); --dry-run prints the prompt only.
"""

import argparse
import json
import sys
import time
from pathlib import Path

from app.agents.debate import DebateContext, build_debate_context
from app.agents.storage import DebateRepository
from app.core.config import Settings, get_settings
from app.db import make_engine
from app.evidence.context import render_line
from app.evidence.store import EvidenceStore
from app.faithfulness.grounding import ClaimSupportBatch, claim_status, support_template
from app.faithfulness.pipeline import Transcript, context_matches
from app.llm import get_llm

LABELS = Path(__file__).resolve().parents[2] / "tests" / "data" / "claim_labels.json"
ORDER = {"supported": 2, "partly": 1, "unsupported": 0}


def load_labels(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data["claims"] if isinstance(data, dict) else data
    for r in rows:
        assert r["label"] in ORDER, r
    return rows


def combined_prompt(sections: list[tuple[DebateContext, list]]) -> str:
    """Several runs in one user message: each with its own header, evidence lines and prefixed claim ids."""
    parts: list[str] = []
    all_ids: list[str] = []
    for ctx, statuses in sections:
        short = statuses[0][0]
        parts += [f"=== DEBATE {short}: TICKER {ctx.ticker} (PSX), AS OF {ctx.as_of.isoformat()} (after the close), HORIZON {ctx.horizon_days} trading days ===",
                  "EVIDENCE (each line is [id] date | kind | source | text):"]
        items = {}
        for _, s in statuses:
            for i in s.shown_items:
                items.setdefault(i.id, i)
        parts += [render_line(i, ctx.as_of) for i in items.values()]
        parts.append("CLAIMS (each cites the ids in brackets; judge each against those items only):")
        for pid, s in statuses:
            parts.append(f"{pid} [cites {', '.join(i.id for i in s.shown_items)}]: {s.claim.text}")
            all_ids.append(pid)
        parts.append("")
    parts.append(f"Answer for every one of these claim ids: {', '.join(all_ids)}. Reply with the JSON object now.")
    return "\n".join(parts)


def agreement(rows: list[dict], answers: dict[str, str]) -> dict:
    exact = sum(1 for r in rows if answers.get(r["pid"]) == r["label"])
    within = sum(1 for r in rows if r["pid"] in answers and abs(ORDER[answers[r["pid"]]] - ORDER[r["label"]]) <= 1)
    answered = sum(1 for r in rows if r["pid"] in answers)
    conf = {}
    for r in rows:
        a = answers.get(r["pid"], "no answer")
        conf[(r["label"], a)] = conf.get((r["label"], a), 0) + 1
    return {"n": len(rows), "answered": answered, "exact": exact, "within_one_step": within, "confusion": conf}


def main(argv=None, settings: Settings | None = None, llm=None, store: EvidenceStore | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--labels", default=str(LABELS))
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    settings = settings or get_settings()
    rows = load_labels(Path(a.labels))
    repo = DebateRepository(make_engine(settings))
    store = store or EvidenceStore.load(settings)
    sections: list[tuple[DebateContext, list]] = []
    for run_id in dict.fromkeys(r["run_id"] for r in rows):
        run = repo.get(run_id)
        if run is None:
            print(f"no stored run {run_id}", file=sys.stderr)
            return 2
        ctx = build_debate_context(store, run.ticker, run.as_of, run.horizon_days, settings, run.question)
        if not context_matches(run, ctx):
            print(f"the rebuilt context of {run_id[:8]} differs from the stored one", file=sys.stderr)
            return 2
        t = Transcript.of(run)
        claims = {c.id: (arg.role, c) for arg in t.arguments for c in arg.claims}
        statuses = []
        for r in [r for r in rows if r["run_id"] == run_id]:
            role, claim = claims[r["claim_id"]]
            r["pid"] = f"{run_id[:4]}-{claim.id}"
            r["text"] = claim.text
            statuses.append((r["pid"], claim_status(claim, role, ctx, settings, store)))
        sections.append((ctx, statuses))
    t = support_template()
    user = combined_prompt(sections)
    print(f"{len(rows)} labelled claims from {len(sections)} runs; prompt about {len(user) // 3:,} tokens (estimate); template {t.version}")
    if a.dry_run:
        print(user)
        return 0
    llm = llm or get_llm(settings.model_copy(update={"llm_max_output_tokens": settings.debate_max_output_tokens}))
    started = time.perf_counter()
    res = llm.complete_json_with_meta(t.system, user, ClaimSupportBatch)
    m = res.meta
    answers = {v.claim_id: v.support for v in res.parsed.verdicts}
    reasons = {v.claim_id: v.reason for v in res.parsed.verdicts}
    agg = agreement(rows, answers)
    print(f"model {m.provider}:{m.model}; tokens prompt {m.prompt_tokens} completion {m.completion_tokens}; {time.perf_counter() - started:.1f} s; cached {m.cached}")
    print(f"agreement: exact {agg['exact']}/{agg['n']} = {agg['exact'] / agg['n']:.0%}; within one step {agg['within_one_step']}/{agg['n']}; answered {agg['answered']}/{agg['n']}")
    print("\n| Claim | Human | Model | Human reason | Model reason |\n|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['pid']} | {r['label']} | {answers.get(r['pid'], 'no answer')} | {r['reason']} | {reasons.get(r['pid'], '')} |")
    print("\nconfusion (human, model) -> count:")
    for (h, mdl), n in sorted(agg["confusion"].items()):
        print(f"  {h:<12} {mdl:<12} {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
