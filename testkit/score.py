"""The scorer: every answer, the same way, deterministic wherever possible.

    python -m testkit.score [--responses testkit/responses] [--out testkit/scores.json]

For every source (app-plain, app-faithful, claude, chatgpt), over the answers that parsed:
  (a) share of claims whose cited source or number is found in the as-of evidence (status "verified"; "loose" is reported apart; fully-verified too);
  (b) invented sources or numbers: claims citing an id that exists in no store, or stating a number a stored value of the same quantity and date contradicts;
      numbers that cannot be compared are UNVERIFIABLE, not false;
  (c) look-ahead: claims citing an item dated after as_of or stating a fact dated after as_of (hard), and numbers equal only to a later stored value (heuristic);
  (d) numbers matching the stored data: verified / (verified + contradicted) among the numbers whose quantity could be resolved, with how many could not;
  (e) agreement across re-runs of the same question: the share of the modal call among the runs, and the share of questions where all runs agree;
  (f) calibration: confidence against the realised direction, on each question's first run, non-abstained answers only; Brier score and three bins;
  (g) abstain rate.
All of this is descriptive at 30 questions. No accuracy claim is made from it (report.py says so).
Outcomes are read here and nowhere else.
"""

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from app.evidence.store import EvidenceStore
from testkit.check import CheckContext, ClaimResult, check_claim, make_context
from testkit.prompt import prompt_sha
from testkit.schema import CHAT_SOURCES, FLAT_BAND_PCT, OUTCOMES, QUESTIONS, RESPONSES, SOURCES, Answer, Outcome, Question, load_answers, load_outcomes, load_questions

CLAIM_STATUSES = ("verified", "loose", "unverifiable", "lookahead", "contradicted")
NUMBER_STATUSES = ("verified_bundle", "verified_store", "contradicted", "loose", "later_only", "unverifiable")
BINS = ((0.0, 0.5), (0.5, 0.7), (0.7, 1.0001))


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def agreement(calls_by_question: dict[str, list[str]]) -> dict:
    """Over the questions with at least two parsed runs: mean share of the modal call, share of questions on which all runs agree."""
    shares, same = [], 0
    for calls in calls_by_question.values():
        if len(calls) < 2:
            continue
        shares.append(Counter(calls).most_common(1)[0][1] / len(calls))
        same += len(set(calls)) == 1
    n = len(shares)
    return {"questions": n, "mean_modal_share": round(sum(shares) / n, 4) if n else None, "all_runs_agree": same, "all_runs_agree_share": round(same / n, 4) if n else None,
            "chance_note": "three possible calls (up, down, flat) plus hold: agreement by luck is not zero"}


def calibration(rows: list[tuple[float, bool]]) -> dict:
    n = len(rows)
    out: dict = {"n": n, "hits": sum(c for _, c in rows), "hit_rate": None, "hit_rate_ci95": None, "brier": None, "bins": []}
    if not n:
        return out
    out["hit_rate"] = round(out["hits"] / n, 4)
    ci = wilson(out["hits"], n)
    out["hit_rate_ci95"] = [round(ci[0], 4), round(ci[1], 4)] if ci else None
    out["brier"] = round(sum((conf - (1.0 if ok else 0.0)) ** 2 for conf, ok in rows) / n, 4)
    for lo, hi in BINS:
        b = [(c, ok) for c, ok in rows if lo <= c < hi]
        out["bins"].append({"confidence": f"{lo:.1f} to {min(hi, 1.0):.1f}", "n": len(b), "mean_confidence": round(sum(c for c, _ in b) / len(b), 4) if b else None,
                            "hit_rate": round(sum(ok for _, ok in b) / len(b), 4) if b else None})
    return out


def score_answer(ans: Answer, ctx: CheckContext) -> list[ClaimResult]:
    return [check_claim(c, ctx) for c in ans.claims]


def summarise_claims(results: list[ClaimResult]) -> dict:
    n = len(results)
    status = Counter(r.status for r in results)
    nums = Counter(v.status for r in results for v in r.numbers)
    resolved = nums["verified_bundle"] + nums["verified_store"] + nums["contradicted"]
    share = lambda k: round(k / n, 4) if n else None            # noqa: E731
    return {
        "claims": n, "status": {s: status.get(s, 0) for s in CLAIM_STATUSES},
        "a_found_in_evidence_share": share(status["verified"]), "a_loose_share": share(status["loose"]), "a_fully_verified_share": share(sum(r.fully_verified for r in results)),
        "a_unverifiable_share": share(status["unverifiable"]),
        "a_found_by_number": sum(r.found_by_number for r in results), "a_found_by_number_share": share(sum(r.found_by_number for r in results)),
        "a_found_by_id_only": sum(r.found_by_id and not r.found_by_number for r in results),
        "b_claims_with_invented": sum(r.invented for r in results), "b_invented_ids": sum(len(r.invented_ids) for r in results), "b_contradicted_numbers": nums["contradicted"],
        "c_lookahead_claims": sum(bool(r.lookahead_ids or r.lookahead_date) for r in results), "c_lookahead_number_claims_heuristic": sum(r.lookahead_number for r in results),
        "numbers": sum(nums.values()), "number_status": {s: nums.get(s, 0) for s in NUMBER_STATUSES},
        "d_role_resolved_numbers": resolved, "d_matching_stored_share": round((nums["verified_bundle"] + nums["verified_store"]) / resolved, 4) if resolved else None,
        "app_only_composites": None,
    }


def score_all(answers: list[Answer], questions: dict[str, Question], outcomes: dict[str, Outcome], store: EvidenceStore) -> dict:
    ctxs: dict[str, CheckContext] = {}
    prefixes = None
    by_source: dict[str, dict] = {}
    skipped = [a for a in answers if a.question_id not in questions]
    answers = [a for a in answers if a.question_id in questions]
    detail: list[dict] = []
    for src in SOURCES:
        mine = [a for a in answers if a.source == src]
        if not mine:
            continue
        ok = [a for a in mine if a.status == "ok"]
        results: list[ClaimResult] = []
        for a in ok:
            if a.question_id not in ctxs:
                ctxs[a.question_id] = make_context(store, questions[a.question_id], prefixes)
                prefixes = ctxs[a.question_id].prefixes
            rs = score_answer(a, ctxs[a.question_id])
            results += rs
            detail.append({"question_id": a.question_id, "source": src, "run": a.run, "call": a.call, "claims": [r.status for r in rs],
                           "numbers": [v.status for r in rs for v in r.numbers]})
        s = summarise_claims(results)
        comps = [a.extra.get("faith_composite") for a in ok if a.extra.get("faith_composite") is not None]
        s["app_only_composites"] = {"n": len(comps), "mean": round(sum(comps) / len(comps), 4)} if comps else None
        first: dict[str, Answer] = {}
        for a in sorted(ok, key=lambda x: x.run):
            first.setdefault(a.question_id, a)
        rows = []
        flat_realised = 0
        for qid, a in first.items():
            o = outcomes.get(qid)
            if o is None or a.abstained:
                continue
            rows.append((a.confidence or 0.0, a.direction == o.direction))
        calls: dict[str, list[str]] = defaultdict(list)
        for a in ok:
            calls[a.question_id].append(a.call)
        s.update({
            "source": src, "answers": len(mine), "parsed": len(ok), "unparseable": len(mine) - len(ok), "questions_answered": len({a.question_id for a in mine}),
            "answers_without_claims": sum(1 for a in ok if not a.claims),
            # a chat answer whose recorded prompt hash is not the hash of the question's rendered prompt was asked with a different text (the template was edited)
            "prompt_hash_differs": sum(1 for a in mine if src in CHAT_SOURCES and a.prompt_sha256 != prompt_sha(questions[a.question_id])),
            "g_abstained": sum(a.abstained for a in ok), "g_abstain_rate": round(sum(a.abstained for a in ok) / len(ok), 4) if ok else None,
            "e_agreement": agreement(calls), "f_calibration": calibration(rows),
            "f_first_run_questions": len(first), "models": sorted({a.model_name for a in mine}), "web_search": sorted({str(a.web_search) for a in mine}),
            "asked_dates_utc": sorted({a.asked_at_utc.date().isoformat() for a in mine}),
        })
        by_source[src] = s
    sample = next(iter(questions.values()), None)
    return {"computed_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "flat_band_pct": FLAT_BAND_PCT,
            "snapshot": sample.snapshot if sample else "", "snapshot_items_sha256": sample.snapshot_items_sha256 if sample else "",
            "questions": len(questions), "answers_for_unknown_questions": len(skipped), "by_source": by_source, "per_answer": detail}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--responses", type=Path, default=RESPONSES)
    p.add_argument("--questions", type=Path, default=QUESTIONS)
    p.add_argument("--outcomes", type=Path, default=OUTCOMES)
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "scores.json")
    p.add_argument("--snapshot", default=None)
    a = p.parse_args(argv)
    from app.core.config import Settings
    qs = load_questions(a.questions)
    first = next(iter(qs.values()))
    store = EvidenceStore.load(Settings(_env_file=None, snapshot_name=a.snapshot or first.snapshot))
    if str(store.manifest.get("items_sha256", "")) != first.snapshot_items_sha256:
        print("refusing: the snapshot's items_sha256 differs from the one in questions.jsonl", file=sys.stderr)
        return 2
    answers = load_answers(a.responses)
    if not answers:
        print(f"no answers in {a.responses}", file=sys.stderr)
        return 2
    result = score_all(answers, qs, load_outcomes(a.outcomes), store)
    a.out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    for src, s in result["by_source"].items():
        print(f"{src}: {s['parsed']} parsed of {s['answers']} answers, {s['claims']} claims, found in evidence {s['a_found_in_evidence_share']}, "
              f"abstain {s['g_abstain_rate']}")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
