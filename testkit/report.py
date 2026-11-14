"""Generate testkit/report.md from scores.json (and the blind-label agreement, when labels exist).

    python -m testkit.report [--scores testkit/scores.json] [--out testkit/report.md]

Every number is shown with its n. Results are reported as they come out, including where the app does worse. The sample-size statement is part of the file.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from testkit.blind import KEY, LABELS, SHEET, agreement_report
from testkit.schema import FLAT_BAND_PCT, OUTCOMES, QUESTIONS, load_outcomes, load_questions
from testkit.score import wilson

ROOT = Path(__file__).resolve().parent
WARNING = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."
NAMES = {"app-plain": "App, plain debate", "app-faithful": "App, with faithfulness layer", "claude": "Claude (plain chat)", "chatgpt": "ChatGPT (plain chat)"}


def frac(k: int, n: int) -> str:
    return f"{k} / {n} ({k / n * 100:.0f} %)" if n else "n/a (0)"


def num(x, nd: int = 2) -> str:
    return "n/a" if x is None else f"{x:.{nd}f}"


def table(header: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def sample_statement(n_questions: int, tickers: int, dates: int) -> str:
    lo, hi = wilson(n_questions // 2, n_questions) or (0, 1)
    return f"""## What this sample can and cannot show

- **{n_questions} questions** ({tickers} tickers x {dates} as-of dates, horizons of 1, 2 and 5 trading days, one market, one window of about two months, one snapshot).
  Questions that share a date share the market's move that day, and questions of one ticker are not independent either, so the effective sample is smaller.
- **No accuracy claim can be made from it.** A direction hit rate of 50 % on {n_questions} questions has a 95 % interval of {lo * 100:.0f} % to {hi * 100:.0f} %
  (Wilson); two sources whose hit rates differ by less than that cannot be told apart from luck. The hit rates and the calibration tables below are descriptive:
  they say what happened on these questions, not what the app or a chat will do next.
- **What it can show** are differences in *faithfulness*: how many of a source's claims can be found in the as-of evidence, how many cite things that do not exist or
  are dated after as_of, whether its numbers match the stored data, how often it abstains and how stable its call is across re-runs. Those are counted
  per claim, so their n is larger than the number of questions, but they still come from {n_questions} questions and one model per source: a difference
  shown here is a difference on this sample, not a measured property of the model.
- **Unverifiable is not false.** A chat has no evidence bundle; its claims are checked against the same as-of bundle and the stored data, and what cannot be
  compared is counted as *unverifiable*. A chat that cites true facts from outside the bundle therefore scores low on "found in the evidence" without being wrong.
- Re-runs of one question are not independent samples: calibration and hit rates use each question's first run only; the claim counts use every run.
"""


def render(scores: dict, agree: dict | None, questions: dict, outcomes: dict) -> str:
    srcs = scores["by_source"]
    order = [s for s in NAMES if s in srcs]
    qs = list(questions.values())
    tick = sorted({q.ticker for q in qs})
    dates = sorted({q.as_of for q in qs})
    realised = Counter(o.direction for o in outcomes.values())
    L = ["# FaithfulTrader testkit report", "", f"> {WARNING}", "",
         f"Scores computed: {scores['computed_utc']} (UTC; file `testkit/scores.json`). Snapshot `{scores['snapshot']}` (items sha256 `{scores['snapshot_items_sha256'][:16]}...`); "
         f"data are PSX daily closes and the public sources listed in `docs/data-sources.md`, each item dated and sourced in the snapshot.", "",
         f"Questions: {len(qs)} ({', '.join(tick)}; as-of dates {', '.join(d.isoformat() for d in dates)}). Realised direction on these questions (close to close, "
         f"flat = within {FLAT_BAND_PCT} %): " + ", ".join(f"{k} {v}" for k, v in sorted(realised.items())) + ".", ""]
    if not order:
        return "\n".join(L + ["No answers have been scored yet.", "", sample_statement(len(qs), len(tick), len(dates))])
    L += ["## Sources, models and dates", ""]
    L.append(table(["Source", "Model(s) as recorded", "Web search", "Asked on (UTC dates)"],
                   [[NAMES[s], ", ".join(srcs[s]["models"]), ", ".join(srcs[s]["web_search"]), ", ".join(srcs[s]["asked_dates_utc"])] for s in order]))
    L += ["", "## 1. Coverage", ""]
    L.append(table(["Source", "Answers", "Parsed", "Unparseable", "Questions answered", "Answers with no claim", "Abstain rate (g)", "Asked with a different prompt text"],
                   [[NAMES[s], str(srcs[s]["answers"]), str(srcs[s]["parsed"]), str(srcs[s]["unparseable"]), f"{srcs[s]['questions_answered']} of {len(qs)}",
                     str(srcs[s]["answers_without_claims"]), frac(srcs[s]["g_abstained"], srcs[s]["parsed"]),
                     str(srcs[s]["prompt_hash_differs"]) if s in ("claude", "chatgpt") else "n/a"] for s in order]))
    L += ["", "## 2. Faithfulness of the claims", "",
          "Same deterministic checker for every source, on the claim text (`testkit/check.py`). *Found* = a cited evidence id exists on or before as_of, or a number equals "
          "the stored value of the quantity it names. *Loose* = equals some stored number but its quantity is unclear. *Unverifiable* = nothing stored to compare with. "
          "*Contradicted* = a stored value of the same quantity and date says otherwise, or an id exists in no store.", ""]
    rows = []
    for s in order:
        x = srcs[s]
        n = x["claims"]
        rows.append([NAMES[s], str(n), frac(x["a_found_by_number"], n), frac(x["status"]["verified"], n), frac(x["a_found_by_id_only"], n), frac(x["status"]["loose"], n),
                     frac(x["status"]["unverifiable"], n), frac(x["b_claims_with_invented"], n), frac(x["c_lookahead_claims"], n), str(x["c_lookahead_number_claims_heuristic"])])
    L.append(table(["Source", "Claims", "(a) Found by a number (same rule for every source)", "(a) Found by a number or a cited id", "of which by cited id only (the app cites ids; chats do not)",
                    "Loose", "Unverifiable", "(b) Invented source or number", "(c) Look-ahead (hard)", "(c) Number equals only a later value (heuristic, count)"], rows))
    L += ["", "The comparable figure is the first one: it asks of every source the same thing, that a number in the claim equals the stored value of the quantity it names. "
          "A cited id exists for the app by construction (it can only cite what it was shown), so \"by a number or a cited id\" favours the app."]
    L += ["", "**(d) Numbers against the stored data** (only numbers whose quantity could be resolved; the rest are not counted as wrong):", ""]
    L.append(table(["Source", "Numbers", "Quantity resolved", "Matching the stored value", "Contradicted", "Could not be compared"],
                   [[NAMES[s], str(srcs[s]["numbers"]), str(srcs[s]["d_role_resolved_numbers"]),
                     frac(srcs[s]["number_status"]["verified_bundle"] + srcs[s]["number_status"]["verified_store"], srcs[s]["d_role_resolved_numbers"]),
                     str(srcs[s]["number_status"]["contradicted"]), str(srcs[s]["number_status"]["loose"] + srcs[s]["number_status"]["later_only"] + srcs[s]["number_status"]["unverifiable"])]
                    for s in order]))
    comps = [(s, srcs[s]["app_only_composites"]) for s in order if srcs[s].get("app_only_composites")]
    if comps:
        L += ["", "App-only column (the app's own id-based faithfulness composite, weakest of its checks; not comparable with the chats): "
              + "; ".join(f"{NAMES[s]}: mean {c['mean']:.2f} over {c['n']} answers" for s, c in comps) + "."]
    L += ["", "## 3. Agreement across re-runs (e)", ""]
    L.append(table(["Source", "Questions with 2+ parsed runs", "Mean share of the modal call", "Questions where all runs agree"],
                   [[NAMES[s], str(srcs[s]["e_agreement"]["questions"]), num(srcs[s]["e_agreement"]["mean_modal_share"]),
                     frac(srcs[s]["e_agreement"]["all_runs_agree"], srcs[s]["e_agreement"]["questions"])] for s in order]))
    L += ["", "Calls are up, down, flat or hold; the app's runs use the model with the answer cache off, so a repeat is a real second answer.", "",
          "## 4. Calibration and hit rate (f), descriptive only", "",
          f"First run of each question, non-abstained answers, against the realised direction (flat = within {FLAT_BAND_PCT} %). Brier score: 0 is best; always saying 0.5 gives 0.25.", ""]
    rows = []
    for s in order:
        c = srcs[s]["f_calibration"]
        ci = c["hit_rate_ci95"]
        rows.append([NAMES[s], str(c["n"]), frac(c["hits"], c["n"]), f"{ci[0] * 100:.0f} % to {ci[1] * 100:.0f} %" if ci else "n/a", num(c["brier"], 3)])
    L.append(table(["Source", "Answers with a call (n)", "Direction right", "95 % interval (Wilson)", "Brier score"], rows))
    L += ["", "Reliability bins (confidence of the answer against how often it was right):", ""]
    rows = []
    for s in order:
        for b in srcs[s]["f_calibration"]["bins"]:
            rows.append([NAMES[s], b["confidence"], str(b["n"]), num(b["mean_confidence"]), num(b["hit_rate"])])
    L.append(table(["Source", "Confidence bin", "n", "Mean confidence", "Share right"], rows))
    L += ["", "## 5. Human labels on a blind sample of claims", ""]
    if agree and agree["labelled_by_both"]:
        L += [f"Two labellers, source hidden (`blind_labels.csv`; labels: {', '.join(LABELS)}). Claims labelled by both: {agree['labelled_by_both']} of {agree['claims_in_sheet']}. "
              f"Percent agreement {agree['percent_agreement'] * 100:.0f} %, Cohen's kappa {num(agree['cohen_kappa'])} (n = {agree['labelled_by_both']}).", ""]
        if agree["by_source"]:
            L.append(table(["Source", "Claims both agreed on"] + list(LABELS), [[NAMES.get(s, s), str(v["agreed_claims"])] + [str(v[l]) for l in LABELS] for s, v in agree["by_source"].items()]))
            L += ["", "Checker status against the labels both agreed on:", ""]
            L.append(table(["Checker status"] + list(LABELS), [[st] + [str(c.get(l, 0)) for l in LABELS] for st, c in agree["checker_vs_humans"].items()]))
    else:
        L += ["Not done yet: no claim has been labelled by both people. Give them `blind_labels.csv` and the `evidence/` folder (not `blind_key.csv`), then run "
              "`python -m testkit.blind agree` and this report again."]
    L += ["", sample_statement(len(qs), len(tick), len(dates)), "## Limits of the checker", "",
          "- A number is checked against the quantity its nearby words name (`app/evidence/roles.py`); phrases outside its alias table are \"unknown\" and fall back to *loose*.",
          "- The as-of bundle holds the latest indicators and about 30 days of items; stored data of any earlier date is also used for numbers with a stated date.",
          "- Plain chats may have web search on and may know of events after as_of: look-ahead is *measured* here (c), not prevented. Their stated models and the web-search setting are in the table above.",
          "- The app's claims are the original debate's claims the judge did not reject, with their evidence ids and (for the checker) the date of what they cite; the chats' claims are what they chose to state. The sets are not the same kind of object.",
          "- The blind sheet hides ids, models and runs, but wording and style can still show which source wrote a claim.",
          "- This is a retrospective test on stored data. It does not replace a forward test made before the horizon starts (`docs/testkit.md`).", "", f"> {WARNING}", ""]
    return "\n".join(L)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--scores", type=Path, default=ROOT / "scores.json")
    p.add_argument("--out", type=Path, default=ROOT / "report.md")
    p.add_argument("--empty", action="store_true", help="write the report for a testkit with no scored answers yet (sample statement and tables' shape only)")
    a = p.parse_args(argv)
    if a.empty:
        qs = load_questions(QUESTIONS)
        first = next(iter(qs.values()))
        a.out.write_text(render({"by_source": {}, "computed_utc": "no answers scored yet", "snapshot": first.snapshot, "snapshot_items_sha256": first.snapshot_items_sha256},
                                None, qs, load_outcomes(OUTCOMES)), encoding="utf-8")
        print(f"wrote {a.out}")
        return 0
    if not a.scores.exists():
        print(f"{a.scores} not found: run `python -m testkit.score` first", file=sys.stderr)
        return 2
    agree = agreement_report() if SHEET.exists() and KEY.exists() else None
    a.out.write_text(render(json.loads(a.scores.read_text(encoding="utf-8")), agree, load_questions(QUESTIONS), load_outcomes(OUTCOMES)), encoding="utf-8")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
