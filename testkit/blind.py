"""Blind labelling of claims by two people, and their agreement.

    python -m testkit.blind generate [--max-rows 120] [--seed 20261114] [--runs 1]   # writes blind_labels.csv (for the labellers), blind_key.csv (NOT for them)
    python -m testkit.blind agree                                                    # after both label columns are filled

`blind_labels.csv` has one row per claim, shuffled with a fixed seed, with no source, model name, run or evidence-id format: ids in the claim and its source are
replaced by "source name, date" (the same form for every source), so the app's claims and the chats' claims look alike. The labellers judge each claim
against the **as-of evidence file** of its question (`testkit/evidence/Qxx.txt`: exactly what the app's agents were shown) and write, in `label_1` and `label_2`:

    supported    the main statement is in the evidence file and the numbers match it
    partly       the facts are there but the claim adds an inference, a trend or a rule of thumb the evidence does not state
    not_found    the claim may be true but the evidence file does not hold it (this is NOT "false"; it matches the checker's "unverifiable")
    contradicted the evidence file says something different (a number or a fact)

Do not look at blind_key.csv, and do not talk to the other labeller, until both columns are filled. The key maps each blind id to its source, run and the
checker's status, so the report can compare the labels with the deterministic checker after the fact.
"""

import argparse
import csv
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

from app.agents.debate import build_debate_context
from app.core.config import Settings
from app.evidence.store import EvidenceStore
from testkit.check import check_claim, id_tokens, make_context
from testkit.schema import RESPONSES, SOURCES, Answer, Question, load_answers, load_questions

ROOT = Path(__file__).resolve().parent
SHEET = ROOT / "blind_labels.csv"
KEY = ROOT / "blind_key.csv"
EVIDENCE_DIR = ROOT / "evidence"
LABELS = ("supported", "partly", "not_found", "contradicted")
SHEET_COLUMNS = ["blind_id", "question_id", "ticker", "as_of", "horizon_days", "claim_text", "cited_source", "fact_date", "evidence_file",
                 "label_1", "reason_1", "label_2", "reason_2"]
KEY_COLUMNS = ["blind_id", "source", "question_id", "run", "claim_index", "checker_status"]


def hide_ids(text: str, store: EvidenceStore, as_of, prefixes) -> str:
    """Replace every evidence id in `text` by "source name, date" (or "unknown reference" when it is in no store), so the id format cannot give the source away."""
    for tok in id_tokens(text, prefixes):
        item = store.get(tok)
        text = text.replace(tok, f"{item.source}, {item.date.isoformat()}" if item else "unknown reference")
    return text


def write_evidence_files(store: EvidenceStore, questions: dict[str, Question], out: Path = EVIDENCE_DIR) -> None:
    out.mkdir(exist_ok=True)
    s = Settings(_env_file=None)
    for q in questions.values():
        ctx = build_debate_context(store, q.ticker, q.as_of, q.horizon_days, s)
        (out / f"{q.id}.txt").write_text(f"TICKER: {q.ticker} (PSX)  AS OF: {q.as_of}  HORIZON: {q.horizon_days} trading day(s)\n\n{ctx.text}\n", encoding="utf-8")


def sheet_has_labels(path: Path) -> bool:
    if not path.exists():
        return False
    with path.open(encoding="utf-8", newline="") as f:
        return any((r.get("label_1") or r.get("label_2") or "").strip() for r in csv.DictReader(f))


def generate(answers: list[Answer], questions: dict[str, Question], store: EvidenceStore, max_rows: int = 120, seed: int = 20261114, runs: tuple[int, ...] = (1,),
             sheet: Path = SHEET, key: Path = KEY, evidence_dir: Path = EVIDENCE_DIR, overwrite: bool = False) -> int:
    if sheet_has_labels(sheet) and not overwrite:
        raise FileExistsError(f"{sheet.name} already holds labels; refusing to overwrite it")
    rng = random.Random(seed)
    ctxs = {}
    pool: dict[str, list[tuple]] = defaultdict(list)
    for a in sorted(answers, key=lambda x: (x.source, x.question_id, x.run)):
        if a.status != "ok" or a.run not in runs or a.question_id not in questions:
            continue
        q = questions[a.question_id]
        ctx = ctxs.setdefault(q.id, make_context(store, q))
        for k, c in enumerate(a.claims):
            pool[a.source].append((a, q, k, c, check_claim(c, ctx).status, ctx))
    sources = [s for s in SOURCES if pool.get(s)]
    per = max_rows // len(sources) if sources else 0
    chosen: list[tuple] = []
    for s in sources:
        rows = pool[s][:]
        rng.shuffle(rows)
        chosen += rows[:per]
    rng.shuffle(chosen)
    write_evidence_files(store, questions, evidence_dir)
    with sheet.open("w", encoding="utf-8", newline="") as fs, key.open("w", encoding="utf-8", newline="") as fk:
        ws, wk = csv.DictWriter(fs, SHEET_COLUMNS), csv.DictWriter(fk, KEY_COLUMNS)
        ws.writeheader()
        wk.writeheader()
        for n, (a, q, k, c, status, ctx) in enumerate(chosen, 1):
            bid = f"B{n:03d}"
            ws.writerow({"blind_id": bid, "question_id": q.id, "ticker": q.ticker, "as_of": q.as_of.isoformat(), "horizon_days": q.horizon_days,
                         "claim_text": hide_ids(c.text, store, q.as_of, ctx.prefixes), "cited_source": hide_ids(c.source, store, q.as_of, ctx.prefixes),
                         "fact_date": c.fact_date.isoformat() if c.fact_date else "", "evidence_file": f"evidence/{q.id}.txt",
                         "label_1": "", "reason_1": "", "label_2": "", "reason_2": ""})
            wk.writerow({"blind_id": bid, "source": a.source, "question_id": q.id, "run": a.run, "claim_index": k, "checker_status": status})
    return len(chosen)


# --- agreement ------------------------------------------------------------------------------------------

def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    n = len(pairs)
    if n == 0:
        return None
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum((ca[k] / n) * (cb[k] / n) for k in set(ca) | set(cb))
    return None if pe == 1 else (po - pe) / (1 - pe)


def read_labels(sheet: Path = SHEET) -> tuple[list[dict], list[str]]:
    rows, problems = [], []
    with sheet.open(encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            for col in ("label_1", "label_2"):
                v = (r.get(col) or "").strip().lower()
                if v and v not in LABELS:
                    problems.append(f"{r['blind_id']} {col}: {v!r} is not one of {', '.join(LABELS)}")
                r[col] = v
            rows.append(r)
    return rows, problems


def agreement_report(sheet: Path = SHEET, key: Path = KEY) -> dict:
    rows, problems = read_labels(sheet)
    both = [(r["label_1"], r["label_2"]) for r in rows if r["label_1"] in LABELS and r["label_2"] in LABELS]
    out: dict = {"claims_in_sheet": len(rows), "labelled_by_both": len(both), "problems": problems, "percent_agreement": None, "cohen_kappa": None, "confusion": {},
                 "by_source": {}, "checker_vs_humans": {}, "note": "the sheet is a sample of claims; n is small, read kappa with that in mind"}
    if both:
        out["percent_agreement"] = round(sum(a == b for a, b in both) / len(both), 4)
        k = cohen_kappa(both)
        out["cohen_kappa"] = round(k, 4) if k is not None else None
        out["confusion"] = {f"{a} / {b}": n for (a, b), n in sorted(Counter(both).items())}
    if key.exists() and both:
        with key.open(encoding="utf-8", newline="") as f:
            kmap = {r["blind_id"]: r for r in csv.DictReader(f)}
        by_src: dict[str, Counter] = defaultdict(Counter)
        cross: dict[str, Counter] = defaultdict(Counter)
        for r in rows:
            if r["label_1"] in LABELS and r["label_2"] in LABELS and r["label_1"] == r["label_2"] and r["blind_id"] in kmap:
                by_src[kmap[r["blind_id"]]["source"]][r["label_1"]] += 1
                cross[kmap[r["blind_id"]]["checker_status"]][r["label_1"]] += 1
        out["by_source"] = {s: {"agreed_claims": sum(c.values()), **{l: c.get(l, 0) for l in LABELS}} for s, c in by_src.items()}
        out["checker_vs_humans"] = {st: dict(c) for st, c in cross.items()}
        out["by_source_note"] = "only claims on which both labellers agree are counted here"
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--max-rows", type=int, default=120)
    g.add_argument("--seed", type=int, default=20261114)
    g.add_argument("--runs", type=int, nargs="*", default=[1])
    g.add_argument("--responses", type=Path, default=RESPONSES)
    g.add_argument("--snapshot", default=None)
    sub.add_parser("agree")
    a = p.parse_args(argv)
    if a.cmd == "agree":
        import json
        print(json.dumps(agreement_report(), indent=1))
        return 0
    qs = load_questions()
    store = EvidenceStore.load(Settings(_env_file=None, snapshot_name=a.snapshot or next(iter(qs.values())).snapshot))
    try:
        n = generate(load_answers(a.responses), qs, store, a.max_rows, a.seed, tuple(a.runs))
    except FileExistsError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(f"wrote {n} claims to {SHEET.name} and the key to {KEY.name}; give the labellers {SHEET.name} and the evidence/ folder only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
