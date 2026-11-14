"""Honest wording (D38, CLAUDE.md rule 8): the banned-phrase scan over every generated text, and the target-feasibility paragraph.

The scan is a list of patterns for guaranteed-profit and no-risk wording. It runs over EVERY string of a suggestion (tests do it, and the builder adds a
warning if a pattern ever matches, so a regression is visible). Our own text avoids the words entirely ("not a promise" would still contain one).
"""

import re
from typing import Iterable

BANNED = [r"\bguarantee", r"\brisk[- ]?free\b", r"\bno[- ]risk\b", r"\bsure[- ](profit|win|thing|bet|gain)", r"\bcan(no|')?t lose\b", r"\bcannot lose\b",
          r"\bcertain(ly)? (to|profit|gain|win|rise)", r"\bwill (definitely|surely|certainly)\b", r"\b100 ?% (safe|sure|profit|certain)", r"\bassured\b",
          r"\bpromise", r"\bsafe bet\b", r"\bcan(no|')?t go wrong\b", r"\bdouble your money\b", r"\bfree money\b", r"\bwithout (any )?risk\b"]
_BANNED = [re.compile(p, re.IGNORECASE) for p in BANNED]


def strings_of(obj) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from strings_of(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from strings_of(v)


def banned_hits(obj) -> list[tuple[str, str]]:
    """(pattern, text) for every banned pattern found in any string inside `obj` (a dict / list / str)."""
    hits = []
    for s in strings_of(obj):
        for p in _BANNED:
            if p.search(s):
                hits.append((p.pattern, s[:160]))
    return hits


def pct(x: float | None, digits: int = 0) -> str:
    return "n/a" if x is None else f"{x * 100:.{digits}f} %"


def likelihood(share: float | None, unlikely: float) -> str:
    if share is None:
        return "cannot be judged (no usable windows)"
    if share < unlikely:
        return "unlikely historically"
    if share < 0.5:
        return "reached in a minority of past windows"
    return "reached in about half or more of past windows"


def feasibility(target_pct: float, horizon: int, picks: list[dict], portfolio: dict | None, unlikely: float, round_trip_pct: float | None) -> str:
    """One plain paragraph. `picks`: ticker, share_target_first, share_stop_first, n_paths, window_first, window_last, mean_net. `portfolio`: share_reach_target,
    n_distinct_windows, n_non_overlapping, first_date, last_date, median_pct."""
    d = "day" if horizon == 1 else "days"
    out = [f"Your target is +{target_pct:g} % after fees over {horizon} trading {d}."]
    if round_trip_pct is not None:
        out.append(f"Buying and selling costs about {round_trip_pct:.2f} % in fees (defaults to confirm), so the price itself has to rise about "
                   f"{target_pct + round_trip_pct:.2f} %.")
    for p in picks:
        if not p.get("n_paths"):
            out.append(f"{p['ticker']}: no usable past windows, so the target cannot be checked against history.")
            continue
        mean = p.get("mean_net")
        out.append(f"{p['ticker']}: in {p['n_paths']} past {horizon}-day windows ({p['window_first']} to {p['window_last']}), entering at the next open, the "
                   f"target was reached before the stop in {pct(p['share_target_first'])} of them and the stop came first in {pct(p['share_stop_first'])}: "
                   f"{likelihood(p['share_target_first'], unlikely)}."
                   + (f" The average result of those windows after fees was {mean:+.2f} % (an average; some windows lost)." if mean is not None else "")
                   + (" A high hit rate with a negative average means the losses at the stop and at the end of the losing windows were larger than the "
                      "small gains at the target: reaching the target often did not make money on average."
                      if mean is not None and mean < 0 and (p.get("share_target_first") or 0) >= 0.5 else ""))
    if portfolio and portfolio.get("share_reach_target") is not None:
        out.append(f"The whole proposed portfolio (return on all your money, idle cash included) reached the target in {pct(portfolio['share_reach_target'])} "
                   f"of re-sampled historical windows ({portfolio['n_distinct_windows']} distinct, about {portfolio['n_non_overlapping']} non-overlapping, "
                   f"{portfolio['first_date']} to {portfolio['last_date']}): {likelihood(portfolio['share_reach_target'], unlikely)}.")
    elif portfolio is not None:
        out.append("The portfolio would hold no stock after these actions, so its return over the horizon is zero apart from fees.")
    out.append("These are frequencies of what happened before, not forecasts; past windows overlap and markets change.")
    return " ".join(out)
