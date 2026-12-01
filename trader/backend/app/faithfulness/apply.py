"""Apply the faithfulness layer to a STORED debate run (Prompt 7).

    python -m app.faithfulness.apply --run-id 0899c8ed... [--level L0|L1|L2] [--no-save] [--force] [--copy]

The run's context is rebuilt from the configured snapshot and signal store (SNAPSHOT_NAME, SIGNALS_STORE) and must hash to what the stored run saw
(`context_hash`); otherwise the command refuses unless --force. The plain prediction is kept; the report, the final prediction and the layer's calls are added
to the run and the run is saved again (`--copy`: saved as a new run with a new id, so two levels can sit side by side; the copy's `question` field is unchanged
and its `notes` name the source run). L1 and L2 call the configured model (not part of the tests). Exit code 0 ok, 1 the layer reported an error, 2 cannot start.
"""

import argparse
import sys
import uuid
from datetime import datetime, timezone

from app.agents.debate import DebateInputError, build_debate_context
from app.agents.run_debate import report as debate_report
from app.agents.storage import DebateRepository
from app.core.config import Settings, get_settings
from app.db import make_engine
from app.evidence.store import EvidenceStore, EvidenceStoreError
from app.faithfulness.pipeline import apply_layer, context_matches
from app.llm import get_llm
from app.llm.base import LLM, LLMUnavailable


def main(argv=None, settings: Settings | None = None, llm: LLM | None = None, store: EvidenceStore | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--run-id", required=True)
    p.add_argument("--level", choices=("L0", "L1", "L2"), default=None)
    p.add_argument("--no-save", action="store_true")
    p.add_argument("--force", action="store_true", help="apply even if the rebuilt context differs from the one the run saw")
    p.add_argument("--copy", action="store_true", help="store the result as a new run (new id) and leave the original run as it is")
    a = p.parse_args(argv)
    settings = settings or get_settings()
    repo = DebateRepository(make_engine(settings))
    run = repo.get(a.run_id)
    if run is None:
        print(f"no stored run {a.run_id!r}", file=sys.stderr)
        return 2
    if run.status != "ok":
        print(f"run {a.run_id} has status {run.status}: nothing to check", file=sys.stderr)
        return 2
    level = a.level or settings.faith_level
    try:
        store = store or EvidenceStore.load(settings)
        if llm is None and level != "L0":
            llm = get_llm(settings.model_copy(update={"llm_max_output_tokens": settings.debate_max_output_tokens}))
        ctx = build_debate_context(store, run.ticker, run.as_of, run.horizon_days, settings, run.question)
    except (EvidenceStoreError, LLMUnavailable, DebateInputError) as exc:
        print(f"cannot start: {exc}", file=sys.stderr)
        return 2
    if not context_matches(run, ctx):
        msg = f"the rebuilt context ({ctx.context_hash[:12]}...) is not the one the run saw ({run.context_hash[:12]}...): another snapshot or signal store?"
        if not a.force:
            print(f"refusing: {msg} (use --force to apply anyway)", file=sys.stderr)
            return 2
        print(f"warning: {msg}", file=sys.stderr)
    source = run.run_id
    if a.copy:
        run = run.model_copy(update={"run_id": uuid.uuid4().hex, "created_at": datetime.now(timezone.utc), "faithfulness": None, "final_prediction": None})
    apply_layer(run, ctx, llm, settings, level, store)
    if a.copy and run.faithfulness is not None:
        run.faithfulness.notes.append(f"applied to a copy of stored run {source}")
    if not a.no_save:
        repo.save(run)
    print(debate_report(run, ctx))
    return 1 if run.faithfulness is not None and run.faithfulness.error else 0


if __name__ == "__main__":
    sys.exit(main())
