"""Write the blank claim-label sheet for hand labelling (Prompt 7b, item 4).

    python -m app.faithfulness.label_sheet [--out tests/data/claim_labels_blank.csv] [--runs 0899c8ed 5305d734 5f75f0ed] [--extra 2]

30 claims from the stored real runs (the three runs of Prompt 6 hold 26 distinct claims; the last 4 are the first `--extra` claims of the bull's retried case in the
layer's report of the OGDC and the DGKC run: real model-written claims too). Each row has the claim text, the text of the evidence it cites (as rendered for the model)
and EMPTY columns label_1 / reason_1 (rater 1) and label_2 / reason_2 (rater 2). Nothing the checker or the judge said about a claim is in the sheet: the raters
must not see the model's answers. Rows keep a fixed order (run, then claim). No model call is made. The file is UTF-8 with a BOM so a spreadsheet opens it correctly.
"""

import argparse
import csv
import sys
from pathlib import Path

from app.agents.debate import build_debate_context
from app.agents.schemas import AgentArgument
from app.agents.storage import DebateRepository
from app.core.config import Settings, get_settings
from app.db import make_engine
from app.evidence.context import render_line
from app.evidence.store import EvidenceStore
from app.faithfulness.label_check import BLANK
from app.faithfulness.pipeline import Transcript

RUNS = ("0899c8ed", "5305d734", "5f75f0ed")
COLUMNS = ["row", "run_id", "ticker", "as_of", "horizon_days", "claim_id", "source", "claim_text", "cited_ids", "cited_evidence", "label_1", "reason_1", "label_2", "reason_2"]
EXTRA_FROM = ("0899c8ed", "5305d734")


def find_run(repo: DebateRepository, prefix: str):
    for r in repo.list(limit=500):
        if r.run_id.startswith(prefix) and r.status == "ok":
            return repo.get(r.run_id)
    raise LookupError(f"no stored run starting with {prefix}")


def build_rows(repo: DebateRepository, store: EvidenceStore, settings: Settings, runs=RUNS, extra: int = 2) -> list[dict]:
    rows: list[dict] = []

    def add(run, ctx, claim_id, source, text, cited):
        evidence = []
        for eid in cited:
            item = ctx.by_id.get(eid)
            evidence.append(render_line(item, ctx.as_of) if item else f"[{eid}] (this id was not in the evidence set the agents were shown)")
        rows.append({"row": len(rows) + 1, "run_id": run.run_id, "ticker": run.ticker, "as_of": run.as_of.isoformat(), "horizon_days": run.horizon_days, "claim_id": claim_id,
                     "source": source, "claim_text": text, "cited_ids": ", ".join(cited), "cited_evidence": "\n".join(evidence),
                     "label_1": "", "reason_1": "", "label_2": "", "reason_2": ""})

    loaded = []
    for prefix in runs:
        run = find_run(repo, prefix)
        ctx = build_debate_context(store, run.ticker, run.as_of, run.horizon_days, settings, run.question)
        loaded.append((run, ctx))
        for a in Transcript.of(run).arguments:
            for c in a.claims:
                add(run, ctx, c.id, f"{a.role} (the debate)", c.text, c.evidence_ids)
    for run, ctx in loaded:
        if run.run_id[:8] not in EXTRA_FROM or run.faithfulness is None:
            continue
        for call in run.faithfulness.calls:
            if call.step == "bull_retry" and call.parsed:
                arg = AgentArgument.model_validate(call.parsed)
                for c in arg.claims[:extra]:
                    add(run, ctx, c.id, "bull (the retried case in the layer's report)", c.text, c.evidence_ids)
    return rows


def main(argv=None, settings: Settings | None = None, store: EvidenceStore | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", default=str(BLANK))
    p.add_argument("--runs", nargs="+", default=list(RUNS))
    p.add_argument("--extra", type=int, default=2)
    p.add_argument("--force", action="store_true", help="overwrite a sheet that already holds labels")
    a = p.parse_args(argv)
    settings = settings or get_settings()
    out = Path(a.out)
    if out.exists() and not a.force:
        with out.open(encoding="utf-8-sig", newline="") as fh:
            if any((r.get("label_1") or r.get("label_2") or "").strip() for r in csv.DictReader(fh)):
                print(f"{out} already holds labels: not overwritten (--force to overwrite)", file=sys.stderr)
                return 2
    repo = DebateRepository(make_engine(settings))
    rows = build_rows(repo, store or EvidenceStore.load(settings), settings, tuple(a.runs), a.extra)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} claims to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
