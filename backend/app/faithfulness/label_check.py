"""Human labels against the L1 claim-support check (Prompt 7, step 8; reworked in Prompt 7b).

    python -m app.faithfulness.label_check [--labels PATH] [--batch-size 10] [--dry-run] [--force]

Reads ONE label file:
  tests/data/claim_labels_blank.csv    30 claims from the stored real runs, to be labelled by hand by two people WITHOUT seeing the model's answers (columns
                                       label_1 / reason_1 and label_2 / reason_2: supported | partly | unsupported). Used when at least one label is filled in.
  tests/data/claim_labels_author.json  the 20 claims labelled by the author (Claude) in Prompt 7, kept apart. Used when the CSV has no label yet.
(--labels names a file explicitly.) It rebuilds each run's context, renders the cited evidence exactly as the L1 check does, and asks the model once per batch
of at most --batch-size claims of one run (the same `claim_support_check` the pipeline uses: the claim is split into statements, facts need a quote that is really in
the evidence, inferences say whether they follow). The model's label is derived by the rules of grounding.score_analysis.

It reports, for every label source: the confusion matrix (human label x model label), the agreement PER LABEL (of the claims the human called X, how many the model
called X; of the claims the model called X, how many the human called X), exact and within-one-step agreement, Cohen's kappa; with two raters also their agreement
with each other and the model against the claims they agree on. Not tuned on any sample; the numbers are reported as they come out. Not part of the tests (they use
FakeLLM): a real run calls the configured model, and --dry-run prints the prompts and the token estimate without calling it.
"""

import argparse
import csv
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.agents.debate import DebateContext, build_debate_context
from app.agents.schemas import Claim
from app.agents.storage import DebateRepository
from app.core.config import Settings, get_settings
from app.db import make_engine
from app.evidence.store import EvidenceStore
from app.faithfulness.grounding import ClaimAnalysisBatch, SupportCallFailed, claim_status, claim_support_check, support_prompt, support_template
from app.faithfulness.guard import guard_for
from app.faithfulness.pipeline import Transcript, context_matches
from app.llm import get_llm
from app.llm.budget import estimate_tokens

DATA = Path(__file__).resolve().parents[2] / "tests" / "data"
BLANK = DATA / "claim_labels_blank.csv"
AUTHOR = DATA / "claim_labels_author.json"
ORDER = {"supported": 2, "partly": 1, "unsupported": 0}
LABELS = ("supported", "partly", "unsupported")
NO_ANSWER = "no answer"


@dataclass
class LabelRow:
    pid: str
    run_id: str
    claim_id: str
    labels: dict[str, str] = field(default_factory=dict)        # source ("author", "rater_1", "rater_2") -> label
    reasons: dict[str, str] = field(default_factory=dict)
    text: str | None = None                                      # from the CSV; None: read from the stored run
    cited_ids: list[str] | None = None
    horizon_days: int | None = None


def _clean(label: str) -> str | None:
    label = (label or "").strip().lower()
    return label if label in ORDER else None


def load_rows(path: Path) -> list[LabelRow]:
    """The rows of a label file, any labels it has. Raises ValueError for a label that is not supported / partly / unsupported."""
    rows: list[LabelRow] = []
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        for n, r in enumerate(data["claims"] if isinstance(data, dict) else data, 1):
            if _clean(r["label"]) is None:
                raise ValueError(f"{path.name}: row {n} has the label {r['label']!r}")
            rows.append(LabelRow(f"B{n}", r["run_id"], r["claim_id"], {"author": r["label"].strip().lower()}, {"author": r.get("reason", "")}))
        return rows
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for n, r in enumerate(csv.DictReader(fh), 1):
            row = LabelRow(f"B{int(r.get('row') or n)}", r["run_id"], r["claim_id"], text=r["claim_text"], cited_ids=[c.strip() for c in r["cited_ids"].split(",") if c.strip()],
                           horizon_days=int(r["horizon_days"]) if r.get("horizon_days") else None)
            for k in (1, 2):
                raw = (r.get(f"label_{k}") or "").strip()
                if raw:
                    if _clean(raw) is None:
                        raise ValueError(f"{path.name}: row {n}, label_{k} is {raw!r}; use supported, partly or unsupported")
                    row.labels[f"rater_{k}"] = raw.lower()
                    row.reasons[f"rater_{k}"] = (r.get(f"reason_{k}") or "").strip()
            rows.append(row)
    return rows


def default_path() -> Path:
    """The blank sheet once someone has filled in a label, else the author's file."""
    if BLANK.exists() and any(r.labels for r in load_rows(BLANK)):
        return BLANK
    if AUTHOR.exists():
        return AUTHOR
    raise FileNotFoundError(f"neither {BLANK.name} (with labels) nor {AUTHOR.name} exists in {DATA}")


# --- agreement -------------------------------------------------------------------------------------

def confusion(pairs: list[tuple[str, str]]) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for h, m in pairs:
        out[(h, m)] = out.get((h, m), 0) + 1
    return out


def kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Cohen's kappa over the three labels (pairs with no model answer are left out); None when it is undefined."""
    pairs = [(h, m) for h, m in pairs if m in ORDER and h in ORDER]
    n = len(pairs)
    if n == 0:
        return None
    po = sum(1 for h, m in pairs if h == m) / n
    pe = sum((sum(1 for h, _ in pairs if h == k) / n) * (sum(1 for _, m in pairs if m == k) / n) for k in LABELS)
    return None if pe == 1 else (po - pe) / (1 - pe)


def agreement(pairs: list[tuple[str, str]]) -> dict:
    """pairs are (human label, model label or "no answer"). Per label: how many the human called X, how many of those the model called X (recall), how many
    the model called X, how many of those the human called X (precision)."""
    n = len(pairs)
    per = {}
    for k in LABELS:
        h_k = [(h, m) for h, m in pairs if h == k]
        m_k = [(h, m) for h, m in pairs if m == k]
        per[k] = {"human": len(h_k), "model_same": sum(1 for _, m in h_k if m == k), "model": len(m_k), "human_same": sum(1 for h, _ in m_k if h == k)}
    return {"n": n, "answered": sum(1 for _, m in pairs if m in ORDER), "exact": sum(1 for h, m in pairs if h == m),
            "within_one_step": sum(1 for h, m in pairs if m in ORDER and abs(ORDER[h] - ORDER[m]) <= 1), "per_label": per, "confusion": confusion(pairs), "kappa": kappa(pairs)}


def _pct(a: int, b: int) -> str:
    return f"{a}/{b} = {a / b:.0%}" if b else f"{a}/0 = n/a"


def render_agreement(title: str, ag: dict, other: str = "model") -> list[str]:
    L = [f"\n{title}: n = {ag['n']}, answered {ag['answered']}", f"  exact agreement {_pct(ag['exact'], ag['n'])}; within one step {_pct(ag['within_one_step'], ag['answered'])}; "
         f"Cohen's kappa " + (f"{ag['kappa']:.2f}" if ag["kappa"] is not None else "n/a")]
    L.append(f"  per label        human called it   {other} agreed        {other} called it   human agreed")
    for k in LABELS:
        p = ag["per_label"][k]
        L.append(f"  {k:<16} {p['human']:>9}   {_pct(p['model_same'], p['human']):>16}   {p['model']:>12}   {_pct(p['human_same'], p['model']):>14}")
    cols = list(LABELS) + ([NO_ANSWER] if any(m == NO_ANSWER for (_, m) in ag["confusion"]) else [])
    L.append(f"  confusion matrix (rows: human, columns: {other}):")
    L.append("  " + f"{'':<14}" + "".join(f"{c:>13}" for c in cols))
    for h in LABELS:
        L.append("  " + f"{h:<14}" + "".join(f"{ag['confusion'].get((h, c), 0):>13}" for c in cols))
    return L


# --- the run -----------------------------------------------------------------------------------------

def batches_of(rows: list[LabelRow], settings: Settings, store: EvidenceStore, repo: DebateRepository, size: int) -> list[tuple[DebateContext, list]]:
    """(context, claim statuses) per batch: the rows of one run, at most `size` claims together. Raises LookupError / ValueError for a missing or changed run."""
    out: list[tuple[DebateContext, list]] = []
    for run_id in dict.fromkeys(r.run_id for r in rows):
        run = repo.get(run_id)
        if run is None:
            raise LookupError(f"no stored run {run_id}")
        horizon = next((r.horizon_days for r in rows if r.run_id == run_id and r.horizon_days), run.horizon_days)
        ctx = build_debate_context(store, run.ticker, run.as_of, horizon, settings, run.question)
        if not context_matches(run, ctx):
            raise ValueError(f"the rebuilt context of {run_id[:8]} differs from the stored one (another snapshot?)")
        t = Transcript.of(run)
        known = {c.id: (a.role, c) for a in t.arguments for c in a.claims}
        sts = []
        for r in [x for x in rows if x.run_id == run_id]:
            if r.text is None:                                    # a row of the author's JSON: the claim as stored in the run
                role, c = known[r.claim_id]
                r.text, r.cited_ids = c.text, list(c.evidence_ids)
            else:
                role = known[r.claim_id][0] if r.claim_id in known else "bull"
            sts.append(claim_status(Claim(id=r.pid, text=r.text, evidence_ids=r.cited_ids or [], kind="quant"), role, ctx, settings, store))
        for i in range(0, len(sts), size):
            out.append((ctx, sts[i:i + size]))
    return out


def estimate(batches, settings: Settings) -> tuple[int, int, int]:
    """(prompt tokens, completion tokens at the low end, the most a run may use): the prompts plus ~120 tokens a claim, and the largest answer per batch."""
    t = support_template()
    schema = json.dumps(ClaimAnalysisBatch.model_json_schema())
    prompt = sum(estimate_tokens(t.system, support_prompt(ctx, sts), schema) for ctx, sts in batches)
    claims = sum(len(sts) for _, sts in batches)
    return prompt, 120 * claims, prompt + settings.debate_max_output_tokens * len(batches)


def main(argv=None, settings: Settings | None = None, llm=None, store: EvidenceStore | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--labels", default=None, help="a label file (default: the filled-in blank sheet, else the author's file)")
    p.add_argument("--batch-size", type=int, default=10, help="claims per model call (one run per call)")
    p.add_argument("--dry-run", action="store_true", help="print the prompts and the token estimate, call nothing")
    p.add_argument("--force", action="store_true", help="start even if the token guard says the estimate does not fit")
    a = p.parse_args(argv)
    settings = settings or get_settings()
    try:
        path = Path(a.labels) if a.labels else default_path()
        rows = load_rows(path)
    except (FileNotFoundError, ValueError, KeyError) as exc:
        print(f"cannot read the labels: {exc}", file=sys.stderr)
        return 2
    sources = sorted({s for r in rows for s in r.labels})
    if not sources:
        print(f"{path.name} has no label yet: fill in label_1 (and label_2) first", file=sys.stderr)
        return 2
    try:
        store = store or EvidenceStore.load(settings)
        repo = DebateRepository(make_engine(settings))
        batches = batches_of(rows, settings, store, repo, max(a.batch_size, 1))
    except (LookupError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    t = support_template()
    prompt_tokens, low, high = estimate(batches, settings)
    print(f"{path.name}: {len(rows)} claims, label sources {', '.join(sources)}; {len(batches)} model call(s) of at most {a.batch_size} claims; template {t.version}")
    print(f"token estimate: prompts about {prompt_tokens:,}; answers about {low:,} up to {settings.debate_max_output_tokens * len(batches):,} (a reasoning model also spends tokens thinking); "
          f"at most about {high:,} in all")
    if a.dry_run:
        for n, (ctx, sts) in enumerate(batches, 1):
            print(f"\n=== call {n}/{len(batches)}: {ctx.ticker} {ctx.as_of} ===\n{support_prompt(ctx, sts)}")
        return 0
    llm = llm or get_llm(settings.model_copy(update={"llm_max_output_tokens": settings.debate_max_output_tokens}))
    ok, why = guard_for(settings, llm).affords(high)
    if not ok and not a.force:
        print(f"not started: the run may need about {high:,} tokens and {why} (--force to start anyway)", file=sys.stderr)
        return 2
    answers: dict[str, str] = {}
    reasons: dict[str, str] = {}
    tokens = 0
    started = time.perf_counter()
    for n, (ctx, sts) in enumerate(batches, 1):
        try:
            got, rec = claim_support_check(llm, ctx, sts, step=f"label_check_{n}", tol=settings.faith_number_tolerance_pct)
        except SupportCallFailed as exc:
            print(f"call {n}/{len(batches)} failed ({ctx.ticker} {ctx.as_of}): {exc}", file=sys.stderr)
            continue
        tokens += rec.tokens
        print(f"call {n}/{len(batches)} {ctx.ticker} {ctx.as_of}: {len(got)} of {len(sts)} answered; tokens prompt {rec.prompt_tokens} completion {rec.completion_tokens}; model {rec.model}")
        for cid, v in got.items():
            answers[cid], reasons[cid] = v.support, v.reason
    print(f"total {tokens:,} tokens, {time.perf_counter() - started:.1f} s")
    for src in sources:
        pairs = [(r.labels[src], answers.get(r.pid, NO_ANSWER)) for r in rows if src in r.labels]
        print(*render_agreement(f"{src} vs the model", agreement(pairs)), sep="\n")
    if {"rater_1", "rater_2"} <= set(sources):
        both = [r for r in rows if "rater_1" in r.labels and "rater_2" in r.labels]
        print(*render_agreement("rater_1 vs rater_2", agreement([(r.labels["rater_1"], r.labels["rater_2"]) for r in both]), other="rater_2"), sep="\n")
        agreed = [r for r in both if r.labels["rater_1"] == r.labels["rater_2"]]
        print(*render_agreement("model vs the claims both raters agree on", agreement([(r.labels["rater_1"], answers.get(r.pid, NO_ANSWER)) for r in agreed])), sep="\n")
    print("\n| Claim | Human label(s) | Model | Human reason | Model reason |\n|---|---|---|---|---|")
    for r in rows:
        print(f"| {r.pid} ({r.run_id[:4]}-{r.claim_id}) | " + ", ".join(f"{s}: {l}" for s, l in r.labels.items()) + f" | {answers.get(r.pid, NO_ANSWER)} | "
              + " / ".join(v for v in r.reasons.values() if v) + f" | {reasons.get(r.pid, '')} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
