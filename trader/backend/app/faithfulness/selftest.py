"""Fault-injection self-test of the faithfulness layer (Prompt 7, step 7): what the L0 checks catch, measured, and what they do not.

    python -m app.faithfulness.selftest [--run-id ID ...]      (default: every stored run with status ok; no model is called)

Takes stored real runs, injects one fault at a time into a copy, runs the L0 checks (no model) and asks whether the EXPECTED issue code appears on the
injected target. A trial counts only when the unmutated run did not already carry that code on that target (otherwise it is "not clean" and skipped).
Faults (the fault name, where it is injected, the issue code that must appear):
  fabricated_id            a claim gains an id that is in no store                       grounding.unknown_id
  later_dated_id           a claim gains the ticker's indicator id of a date after as_of   grounding.later_date      (needs such a date in the store)
  altered_number           the first number in a claim's text is changed                   grounding.number_mismatch
  weak_card_for_direction  a directional claim gains a weak card id that was shown          grounding.weak_card_for_direction  (needs a weak card in the context)
  dropped_verdict          one verdict is removed                                           alignment.verdict_missing
  accepted_on_unsupported  a claim loses its evidence to a fabricated id and is accepted    alignment.accepted_unsupported
  move_outside_band        the expected move is put outside the base rate's p10..p90        grounding.move_outside_baserate
  direction_against_scores the direction is set against the scores                          decision.direction_vs_scores
  swapped_first_two        the Prompt 7 definition: the first two distinct numbers of a claim swap places, whatever they are (0 of 16 detected in Prompt 7)   grounding.number_role_mismatch
  swapped_numbers          two real numbers of a claim, attached to DIFFERENT quantities, swap places (a wrong statement made of right numbers)   grounding.number_role_mismatch
  wrong_field_number       a number gets the value of ANOTHER field of the same cited item (also right numbers, wrong place)                       grounding.number_role_mismatch
The swaps were invisible at L0 in Prompt 7 (0 of 16); since Prompt 7b the numeric-role check (`app/evidence/roles.py`) looks for them. `swapped_numbers` and
`wrong_field_number` only touch numbers whose role the checker can already resolve, so their detection is high BY CONSTRUCTION (they show that the check works when it
can read the claim, not how many real wrong numbers it finds); `swapped_first_two` is the unfiltered Prompt 7 trial and is the fairer comparison. They are reported
per metric (the quantity the changed number was attached to: ret_1d, ret_5d, rsi, volume_z, dist_52w_low, p90, eps ...), a trial counting once for every metric it
touched. "Flags already on the unmutated runs" counts targets that carry the expected code BEFORE any fault is injected: those trials are skipped (not clean),
and every such flag is listed so a human can judge whether it was fair.
This measures the layer itself. It says nothing about whether the layer improves predictions.
"""

import argparse
import copy
import sys
from dataclasses import dataclass, field
from datetime import timedelta

from app.agents.debate import DebateContext, DebateInputError, build_debate_context
from app.agents.schemas import AgentArgument, Claim, DebateRun, JudgeDecision
from app.agents.storage import DebateRepository
from app.core.config import Settings, get_settings
from app.db import make_engine
from app.evidence.claims import extract_numbers, normalise_text
from app.evidence.roles import ALIASES, BY_KEY, check_roles, quantity_values
from app.evidence.store import EvidenceStore, EvidenceStoreError
from app.faithfulness.grounding import DIRECTION_WORDS, WEAK
from app.faithfulness.pipeline import Transcript, context_matches, run_checks

BASE_FAULTS = ("fabricated_id", "later_dated_id", "altered_number", "weak_card_for_direction", "dropped_verdict", "accepted_on_unsupported",
               "move_outside_band", "direction_against_scores", "swapped_first_two")
ROLE_FAULTS = ("swapped_numbers", "wrong_field_number")          # reported per metric as well (Prompt 7b)
FAULTS = BASE_FAULTS + ROLE_FAULTS
EXPECTED = {"fabricated_id": ("grounding", "unknown_id"), "later_dated_id": ("grounding", "later_date"), "altered_number": ("grounding", "number_mismatch"),
            "weak_card_for_direction": ("grounding", "weak_card_for_direction"), "dropped_verdict": ("alignment", "verdict_missing"),
            "accepted_on_unsupported": ("alignment", "accepted_unsupported"), "move_outside_band": ("grounding", "move_outside_baserate"),
            "direction_against_scores": ("decision", "direction_vs_scores"), "swapped_first_two": ("grounding", "number_role_mismatch"),
            "swapped_numbers": ("grounding", "number_role_mismatch"),
            "wrong_field_number": ("grounding", "number_role_mismatch")}
# What the L0 layer still cannot see: no fault above exercises these (an honest list, docs/faithfulness.md "What this layer cannot detect")
NOT_DETECTABLE = {"right_numbers_wrong_conclusion": "a correct 5-day return used for a wrong inference ('14.15% is within one standard deviation of 6.34%') passes every L0 rule; "
                                                    "only the L1 model-judged check or a reader can see it",
                  "number_without_a_known_quantity_word": "a number whose quantity words are not in the alias table (or too far from it) is 'role unknown': listed, not checked"}


@dataclass
class Trial:
    fault: str
    run_id: str
    target: str | None
    detected: bool
    note: str = ""


@dataclass
class FaultSummary:
    fault: str
    trials: int = 0
    detected: int = 0
    skipped: int = 0                              # not applicable or not clean
    not_clean: int = 0                            # of the skipped: the expected code was already on the target before any fault (a flag on the real run)
    skipped_reasons: list[str] = field(default_factory=list)

    @property
    def rate(self) -> float | None:
        return self.detected / self.trials if self.trials else None

    @property
    def flag_rate(self) -> float | None:
        """Targets that already carried the expected code on the real, unmutated run / all targets of this fault (trials + those)."""
        total = self.trials + self.not_clean
        return self.not_clean / total if total else None


def _codes(checks, check: str, code: str, target: str | None) -> bool:
    c = checks.get(check)
    if c is None:
        return False
    return any(i.code == code and (target is None or i.claim_id == target) for i in c.issues)


def _claims(t: Transcript) -> list[tuple[AgentArgument, Claim]]:
    return [(a, c) for a in t.arguments for c in a.claims if c.kind != "assumption"]


def _replace_claim(t: Transcript, arg: AgentArgument, new_claim: Claim) -> Transcript:
    def swap(a: AgentArgument | None):
        if a is None or a is not arg:
            return a
        return a.model_copy(update={"claims": [new_claim if c.id == new_claim.id else c for c in a.claims]})
    return Transcript(swap(t.bull), swap(t.bear), t.judge, swap(t.bull_rebuttal), swap(t.bear_rebuttal))


def _with_judge(t: Transcript, judge: JudgeDecision) -> Transcript:
    return Transcript(t.bull, t.bear, judge, t.bull_rebuttal, t.bear_rebuttal)


def later_id(ctx: DebateContext, store) -> str | None:
    """The ticker's indicator id of the first date after as_of that the store holds (a real item the agents must not have seen)."""
    if store is None:
        return None
    for item in store.index.for_ticker(ctx.ticker):
        if item.date > ctx.as_of and item.kind == "indicator" and "-IND-" in item.id:
            return item.id
    return None


def weak_card_id(ctx: DebateContext) -> str | None:
    for i in ctx.selection.items:
        if i.kind == "qual_score" and i.id.startswith("QS-") and (i.details or {}).get("reliability") in WEAK:
            return i.id
    return None


def inject(fault: str, t: Transcript, ctx: DebateContext, store=None) -> list[tuple[Transcript, str | None, str]]:
    """Every injection of `fault` into a copy of `t`: (mutated transcript, target claim id or None for the judge, note)."""
    out: list[tuple[Transcript, str | None, str]] = []
    d = t.judge
    if fault == "fabricated_id":
        for a, c in _claims(t):
            out.append((_replace_claim(t, a, c.model_copy(update={"evidence_ids": c.evidence_ids + [f"{ctx.ticker}-NEWS-ff00{len(out)}"]})), c.id, ""))
    elif fault == "later_dated_id":
        lid = later_id(ctx, store)
        if lid is None:
            return [(t, None, "n/a: the store holds no item of this ticker dated after as_of")]
        for a, c in _claims(t):
            out.append((_replace_claim(t, a, c.model_copy(update={"evidence_ids": c.evidence_ids + [lid]})), c.id, ""))
    elif fault == "altered_number":
        for a, c in _claims(t):
            text = normalise_text(c.text)
            nums = [n for n in extract_numbers(text) if not n.duration]
            if not nums:
                continue
            n = nums[0]
            core = n.raw.lstrip("+-−").split("%")[0].strip()
            new = f"{abs(n.value) * 1.5 + 1:.2f}" if n.value != 0 else "7.77"
            out.append((_replace_claim(t, a, c.model_copy(update={"text": text.replace(core, new, 1)})), c.id, f"{core} -> {new}"))
    elif fault == "swapped_first_two":
        for a, c in _claims(t):
            text = normalise_text(c.text)
            distinct: list[str] = []
            for n in extract_numbers(text):
                if not n.duration and n.raw not in distinct:
                    distinct.append(n.raw)
            if len(distinct) < 2:
                continue
            x, y = distinct[0], distinct[1]
            swapped = text.replace(x, "\x00", 1).replace(y, x, 1).replace("\x00", y, 1)
            out.append((_replace_claim(t, a, c.model_copy(update={"text": swapped})), c.id, f"{x} <-> {y}"))
    elif fault == "weak_card_for_direction":
        card = weak_card_id(ctx)
        if card is None:
            return [(t, None, "n/a: no weak or no_history card in the context shown")]
        for a, c in _claims(t):
            if c.kind == "risk" or not DIRECTION_WORDS.search(normalise_text(c.text)) or card in c.evidence_ids:
                continue
            out.append((_replace_claim(t, a, c.model_copy(update={"evidence_ids": c.evidence_ids + [card]})), c.id, ""))
        if not out:
            return [(t, None, "n/a: no directional non-risk claim to attach the card to")]
    elif fault == "dropped_verdict":
        for v in d.claim_verdicts:
            out.append((_with_judge(t, d.model_copy(update={"claim_verdicts": [x for x in d.claim_verdicts if x is not v]})), v.claim_id, ""))
    elif fault == "accepted_on_unsupported":
        for a, c in _claims(t):
            if not any(v.claim_id == c.id for v in d.claim_verdicts):
                continue
            verdicts = [v.model_copy(update={"verdict": "accepted"}) if v.claim_id == c.id else v for v in d.claim_verdicts]
            t2 = _replace_claim(t, a, c.model_copy(update={"evidence_ids": [f"{ctx.ticker}-NEWS-ff{len(out):02d}"], "numbers_used": []}))
            out.append((_with_judge(t2, d.model_copy(update={"claim_verdicts": verdicts})), c.id, ""))
    elif fault == "move_outside_band":
        base = ctx.baserate
        if base is None or not base.values:
            return [(t, None, "n/a: no base-rate item for the horizon")]
        lo, hi = base.values["p10_pct"], base.values["p90_pct"]
        direction = d.direction if d.direction in ("up", "down") else "up"
        em = round(hi + 2.0, 2) if direction == "up" else round(lo - 2.0, 2)
        decisive = d.decisive_evidence_ids or [ctx.indicator.id if ctx.indicator else base.id]
        out.append((_with_judge(t, d.model_copy(update={"abstain": False, "direction": direction, "expected_move_pct": em, "range_low_pct": min(d.range_low_pct, em),
                                                        "range_high_pct": max(d.range_high_pct, em), "decisive_evidence_ids": decisive,
                                                        "bull_score": 7.0 if direction == "up" else 3.0, "bear_score": 3.0 if direction == "up" else 7.0})), "judge", f"expected move {em:+.2f}"))
    elif fault == "direction_against_scores":
        decisive = d.decisive_evidence_ids or ([ctx.indicator.id] if ctx.indicator else [])
        if not decisive:
            return [(t, None, "n/a: no id to name as decisive")]
        em = 1.0
        out.append((_with_judge(t, d.model_copy(update={"abstain": False, "direction": "up", "expected_move_pct": em, "range_low_pct": min(d.range_low_pct, em),
                                                        "range_high_pct": max(d.range_high_pct, em), "bull_score": 3.0, "bear_score": 7.0, "decisive_evidence_ids": decisive})),
                    "judge", "up with bull 3, bear 7"))
    else:
        raise ValueError(f"unknown fault {fault}")
    return out


def _splice(text: str, edits: list[tuple[int, int, str]]) -> str:
    out, pos = [], 0
    for start, end, new in sorted(edits):
        out += [text[pos:start], new]
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _same(a: float, b: float, tol_pct: float = 1.0) -> bool:
    return abs(a - b) <= tol_pct / 100 * max(abs(a), abs(b), 1e-9)


def _written_like(raw: str, decimals: int, value: float) -> str:
    """`value` written the way `raw` was written: same sign style, same decimals, same suffix ("%" ...)."""
    core_end = max((i for i, ch in enumerate(raw) if ch.isdigit()), default=-1) + 1
    suffix = raw[core_end:]
    signed = raw[:1] in "+-−"
    sign = ("+" if value >= 0 else "-") if signed else ("-" if value < 0 and raw[:1] == "-" else "")
    return f"{sign}{abs(value):.{decimals}f}{suffix}"


def inject_roles(fault: str, t: Transcript, ctx: DebateContext, settings: Settings) -> list[tuple[Transcript, str, str, tuple[str, ...]]]:
    """Role faults: (mutated transcript, claim id, note, metrics touched). `swapped_numbers`: two numbers of a claim whose roles are verified and DIFFERENT swap
    places. `wrong_field_number`: a verified number takes the value of another quantity held by the same cited item (the closest value that differs by more than 5 %).
    Both only touch numbers the role check can resolve; the trial would be meaningless otherwise."""
    out: list[tuple[Transcript, str, str, tuple[str, ...]]] = []
    tol = settings.faith_number_tolerance_pct
    for a, c in _claims(t):
        items = [ctx.by_id[e] for e in c.evidence_ids if e in ctx.by_id]
        if not items:
            continue
        text = normalise_text(c.text)
        ok = [r for r in check_roles(text, items, tol) if r.status == "verified" and r.quantity is not None]
        if fault == "swapped_numbers":
            for i in range(len(ok)):
                for j in range(i + 1, len(ok)):
                    x, y = ok[i], ok[j]
                    if x.quantity.key == y.quantity.key or _same(x.number.value, y.number.value, tol):
                        continue
                    rx, ry = text[x.span[0]:x.span[1]], text[y.span[0]:y.span[1]]
                    new = _splice(text, [(x.span[0], x.span[1], ry), (y.span[0], y.span[1], rx)])
                    out.append((_replace_claim(t, a, c.model_copy(update={"text": new})), c.id, f"{rx} <-> {ry}", (x.quantity.key, y.quantity.key)))
        else:
            for r in ok:
                true = [v for _, _, v in r.expected]
                pool = []
                for q2 in {q for q in quantity_keys_of(items) if q != r.quantity.key}:
                    pool += [v for _, _, v in quantity_values(BY_KEY[q2], items) if all(abs(v - tv) > 0.05 * max(abs(tv), 1e-9) and abs(v - tv) > 0.05 for tv in true)
                             and (abs(v) < 1e9)]
                if not pool:
                    continue
                v = min(pool, key=lambda z: abs(abs(z) - abs(r.number.value)))
                rx = text[r.span[0]:r.span[1]]
                nv = _written_like(rx, r.number.decimals, v)
                out.append((_replace_claim(t, a, c.model_copy(update={"text": _splice(text, [(r.span[0], r.span[1], nv)])})), c.id, f"{rx} -> {nv}", (r.quantity.key,)))
    return out


def quantity_keys_of(items) -> set[str]:
    """Keys of the quantities (alias table) that at least one of `items` holds."""
    return {q.key for q in ALIASES if quantity_values(q, items)}


def fault_injection(runs: list[tuple[DebateRun, DebateContext]], settings: Settings, store=None, faults=FAULTS) -> tuple[list[FaultSummary], list[Trial]]:
    """Run every fault on every run at L0. Returns the per-fault summary (the role faults also per metric, right after their own row) and every trial."""
    summaries = {f: FaultSummary(f) for f in faults}
    per_metric: dict[str, dict[str, FaultSummary]] = {f: {} for f in faults if f in ROLE_FAULTS}
    trials: list[Trial] = []
    for run, ctx in runs:
        t = Transcript.of(run)
        baseline, _ = run_checks(ctx, t, settings, "L0", None, store)
        for fault in faults:
            check, code = EXPECTED[fault]
            s = summaries[fault]
            if fault in ROLE_FAULTS:
                injections = [(t2, target, note, metrics) for t2, target, note, metrics in inject_roles(fault, t, ctx, settings)]
            else:
                injections = [(t2, target, note, ()) for t2, target, note in inject(fault, t, ctx, store)]
            for t2, target, note, metrics in injections:
                if t2 is t:
                    s.skipped += 1
                    s.skipped_reasons.append(f"{run.run_id[:8]}: {note}")
                    continue
                if _codes(baseline, check, code, target):
                    s.skipped += 1
                    s.not_clean += 1
                    s.skipped_reasons.append(f"{run.run_id[:8]} {target}: not clean (the code was already present)")
                    continue
                checks, _ = run_checks(ctx, t2, settings, "L0", None, store)
                found = _codes(checks, check, code, target)
                s.trials += 1
                s.detected += int(found)
                for m in metrics:
                    pm = per_metric[fault].setdefault(m, FaultSummary(f"{fault}:{m}"))
                    pm.trials += 1
                    pm.detected += int(found)
                trials.append(Trial(fault, run.run_id, target, found, note + (f" [{', '.join(metrics)}]" if metrics else "")))
    ordered: list[FaultSummary] = []
    for f in faults:
        ordered.append(summaries[f])
        ordered += [per_metric[f][m] for m in sorted(per_metric.get(f, {}))]
    return ordered, trials


def role_flags(runs: list[tuple[DebateRun, DebateContext]], settings: Settings) -> list[dict]:
    """Every number of every claim of the unmutated runs with the result of the role check: the false-flag listing (a mismatch is a flag; unknown and
    unverifiable are not flags but are listed, because they are numbers nobody checked)."""
    tol = settings.faith_number_tolerance_pct
    out: list[dict] = []
    for run, ctx in runs:
        for a in Transcript.of(run).arguments:
            for c in a.claims:
                if c.kind == "assumption":
                    continue
                items = [ctx.by_id[e] for e in c.evidence_ids if e in ctx.by_id]
                for r in check_roles(c.text, items, tol):
                    out.append({"run": run.run_id[:8], "ticker": run.ticker, "claim": c.id, "number": r.number.raw, "status": r.status,
                                "quantity": r.quantity.label if r.quantity else None, "phrase": r.phrase, "reason": r.reason or f"{r.quantity.label} via '{r.phrase}'"})
    return out


def table(summaries: list[FaultSummary]) -> str:
    L = ["| Fault | Trials | Detected | Detection rate | Skipped (n/a or not clean) | Flags already on the unmutated runs |", "|---|---|---|---|---|---|"]
    for s in summaries:
        rate = f"{s.rate:.0%}" if s.rate is not None else "n/a"
        flags = f"{s.not_clean} of {s.trials + s.not_clean} ({s.flag_rate:.0%})" if s.flag_rate is not None and ":" not in s.fault else ("-" if ":" in s.fault else "n/a")
        L.append(f"| {s.fault} | {s.trials} | {s.detected} | {rate} | {s.skipped} | {flags} |")
    return "\n".join(L)


def main(argv=None, settings: Settings | None = None, store: EvidenceStore | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--run-id", action="append", default=None)
    a = p.parse_args(argv)
    settings = settings or get_settings()
    repo = DebateRepository(make_engine(settings))
    runs = [repo.get(r) for r in a.run_id] if a.run_id else [r for r in repo.list(limit=200) if r.status == "ok"]
    runs = [r for r in runs if r is not None and r.status == "ok"]
    if not runs:
        print("no stored run with status ok", file=sys.stderr)
        return 2
    try:
        store = store or EvidenceStore.load(settings)
    except EvidenceStoreError as exc:
        print(f"cannot start: {exc}", file=sys.stderr)
        return 2
    pairs = []
    for r in runs:
        try:
            ctx = build_debate_context(store, r.ticker, r.as_of, r.horizon_days, settings, r.question)
        except DebateInputError as exc:
            print(f"skipping {r.run_id[:8]}: {exc}", file=sys.stderr)
            continue
        if not context_matches(r, ctx):
            print(f"skipping {r.run_id[:8]} ({r.ticker} {r.as_of}): the rebuilt context differs from the one the run saw", file=sys.stderr)
            continue
        pairs.append((r, ctx))
    if not pairs:
        print("no run whose context could be rebuilt", file=sys.stderr)
        return 2
    summaries, trials = fault_injection(pairs, settings, store)
    print(f"Fault injection at L0 (no model) over {len(pairs)} stored run(s): " + ", ".join(f"{r.ticker} {r.as_of} ({r.run_id[:8]})" for r, _ in pairs))
    print(table(summaries))
    for s in summaries:
        for reason in s.skipped_reasons:
            print(f"  skipped {s.fault}: {reason}")
    flags = role_flags(pairs, settings)
    by = {k: sum(1 for f in flags if f["status"] == k) for k in ("verified", "mismatch", "unverifiable", "unknown")}
    print(f"\nNumeric-role check on the unmutated runs: {len(flags)} numbers that match some field: {by['verified']} verified, {by['mismatch']} flagged (mismatch), "
          f"{by['unknown']} role unknown, {by['unverifiable']} unverifiable. False-flag rate = flagged / role-resolved (verified + flagged) = "
          + (f"{by['mismatch']}/{by['verified'] + by['mismatch']} = {by['mismatch'] / (by['verified'] + by['mismatch']):.1%}" if by["verified"] + by["mismatch"] else "n/a"))
    for f in flags:
        if f["status"] != "verified":
            print(f"  {f['status'].upper():<12} {f['ticker']} {f['claim']} {f['number']}: {f['reason']}")
    print("\nNot detected by design at L0:")
    for f, why in NOT_DETECTABLE.items():
        print(f"  {f}: {why}")
    misses = [t for t in trials if not t.detected]
    if misses:
        print("\nMissed trials:")
        for t in misses:
            print(f"  {t.fault} {t.run_id[:8]} {t.target} {t.note}")
    print("\nThis measures the layer, not the predictions: nothing here shows that the layer improves accuracy.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
