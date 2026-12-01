"""The claim checker: ONE deterministic, text-based checker for every source (the app's claims and the plain chats' claims alike).

A claim is checked against the question's as-of evidence bundle and against the stored data dated on or before as_of (`CheckContext`). Three outcomes per
number and per claim, never two: it can be **found / verified**, **contradicted** (a stored value of the same quantity on the same date says otherwise) or
**unverifiable** (nothing stored to compare with; this is NOT counted as false).

Per number (`roles.check_roles`, the same attachment rules as the faithfulness layer: a number must equal the field its quantity words name):
  verified_bundle  the role-resolved quantity is in the as-of bundle and equals it
  verified_store   not in the bundle (it holds ~30 days and the latest values) but a stored item of the stated date holds the quantity and equals it
  contradicted     a stored item dated on the claim's own date (fact_date, else the one date in the text) holds that quantity and it is different
  loose            the number equals SOME field or text number of a bundle / same-day item, but its quantity could not be resolved (reported apart: with hundreds of
                   numbers in a bundle a loose match can be coincidence)
  later_only       equals only a stored value dated AFTER as_of (a look-ahead HEURISTIC: it can be a coincidence)
  unverifiable     none of the above
Per source text: an evidence id (format of the store) is `resolved` when it exists on or before as_of, **invented** when it is in no store, **look-ahead** when it
exists but is dated after as_of. Free text ("PSX Data Portal", a URL) is never resolved or called invented: it is unverifiable. For the app the ids are the
cited evidence ids; chats cite no ids, so for them the numbers carry the check.
Whole numbers below 10 with no sign, decimals or % ("claim 1", "3 reasons") are not values and are left out.
A claim cites ids only when it is the app's; "found by cited id" is therefore structural for the app (it can only cite what it was shown), and "found by a number" is the
comparable figure. A number is compared with the items of the claim's own date, the one date in its text and the dates of the items it cites.
Per claim: flags `invented` (an id in no store, or a contradicted number), `lookahead` (an id dated after as_of, or a fact_date after as_of; HARD), `lookahead_number`
(heuristic, not part of the status). Status, first that applies: contradicted, lookahead, verified (a resolved id or a verified number), loose, unverifiable.
"""

import re
from dataclasses import dataclass, field
from datetime import date

from app.core.config import Settings
from app.evidence.bundle import build_bundle
from app.evidence.claims import (check_number, extract_dates, extract_numbers_located, normalise_text, numeric_fields_of, text_numbers_of)
from app.evidence.roles import check_roles
from app.evidence.store import EvidenceStore
from app.schemas import MACRO, EvidenceItem
from testkit.schema import AnswerClaim, Question

TOL = 0.1          # percent. Tighter than the faithfulness layer's 1 %: a chat's number is compared with hundreds of stored ones, and a loose tolerance would "verify" nearby prices by coincidence. Rounding to the claim's own precision is still accepted.
ID_TOKEN = re.compile(r"\b[A-Z][A-Z0-9]*(?:-[A-Za-z0-9]+){2,}\b")


@dataclass
class CheckContext:
    question: Question
    store: EvidenceStore
    bundle_items: list[EvidenceItem]
    bundle_ids: set[str]
    same_day: dict[date, list[EvidenceItem]]
    later_items: list[EvidenceItem]
    prefixes: set[tuple[str, str]]


def _prefixes(store: EvidenceStore) -> set[tuple[str, str]]:
    out = {("QS", "PSX"), ("QSUM", "PSX")}                              # signal cards and the daily summary are built at read time, not stored
    out |= {(t, "PXCTX") for t in store.index.tickers()}                # so is the price context
    for item in store.index:
        parts = item.id.split("-")
        if len(parts) >= 3:
            out.add((parts[0], parts[1]))
    return out


def make_context(store: EvidenceStore, q: Question, prefixes: set | None = None) -> CheckContext:
    s = Settings(_env_file=None)
    bundle = build_bundle(store, q.ticker, q.as_of, s.bundle_window_days, s.price_context_days)
    own = store.index.for_ticker(q.ticker, q.as_of) + store.index.for_ticker(MACRO, q.as_of)
    same_day: dict[date, list[EvidenceItem]] = {}
    for i in own:
        same_day.setdefault(i.date, []).append(i)
    later = [i for i in store.index.for_ticker(q.ticker) if i.date > q.as_of]
    return CheckContext(q, store, list(bundle.items), bundle.ids(), same_day, later, prefixes if prefixes is not None else _prefixes(store))


@dataclass
class NumberVerdict:
    raw: str
    status: str                    # verified_bundle | verified_store | contradicted | loose | later_only | unverifiable
    detail: str = ""


@dataclass
class ClaimResult:
    status: str                    # contradicted | lookahead | verified | loose | unverifiable
    numbers: list[NumberVerdict] = field(default_factory=list)
    resolved_ids: list[str] = field(default_factory=list)
    invented_ids: list[str] = field(default_factory=list)
    lookahead_ids: list[str] = field(default_factory=list)
    other_ticker_ids: list[str] = field(default_factory=list)
    lookahead_date: bool = False
    lookahead_number: bool = False          # heuristic
    invented: bool = False
    fully_verified: bool = False            # a verified element and every role-resolved number verified
    found_by_id: bool = False               # status verified, and a cited id resolved (the app cites ids; chats do not)
    found_by_number: bool = False           # status verified, and at least one number was verified (the same rule for every source)

    @property
    def contradicted_numbers(self) -> int:
        return sum(1 for n in self.numbers if n.status == "contradicted")


def id_tokens(text: str, prefixes: set[tuple[str, str]]) -> list[str]:
    out = []
    for m in ID_TOKEN.finditer(text):
        parts = m.group(0).split("-")
        if (parts[0], parts[1]) in prefixes and m.group(0) not in out:
            out.append(m.group(0))
    return out


def _loose(n, items: list[EvidenceItem]) -> bool:
    return any(check_number(n, numeric_fields_of(i), text_numbers_of(i), TOL).ok for i in items)


def check_claim(claim: AnswerClaim, ctx: CheckContext) -> ClaimResult:
    q, store = ctx.question, ctx.store
    res = ClaimResult(status="unverifiable")
    full = f"{claim.source} {claim.text}"
    for tok in id_tokens(full, ctx.prefixes):
        if store.get(tok, q.as_of) is not None:
            item = store.get(tok, q.as_of)
            (res.resolved_ids if item.ticker in (q.ticker, MACRO) else res.other_ticker_ids).append(tok)
        elif store.exists(tok):
            res.lookahead_ids.append(tok)
        else:
            res.invented_ids.append(tok)
    text_dates = extract_dates(claim.text)
    res.lookahead_date = bool(claim.fact_date and claim.fact_date > q.as_of)
    # The dates a number may belong to: the claim's own date, the one date in its text, and the dates of the items it cites (resolved ids). A claim that cites
    # OGDC-IND-2026-10-30 is about that day even if it never writes the date, so a wrong number is contradicted for the app exactly as it is for a chat that states a date.
    dates = {d for d in (claim.fact_date, text_dates[0] if len(set(text_dates)) == 1 else None) if d}
    dates |= {store.get(t, q.as_of).date for t in res.resolved_ids}
    day_items = [i for d in sorted(dates) if d <= q.as_of for i in ctx.same_day.get(d, [])]

    text = normalise_text(claim.text)
    rb = {r.span: r for r in check_roles(text, ctx.bundle_items, TOL, skip_unmatched=False)}
    rd = {r.span: r for r in check_roles(text, day_items, TOL, skip_unmatched=False)} if day_items else {}
    for n, s, e in extract_numbers_located(text):
        if n.duration or (s, e) not in rb:
            continue                                   # a window ("5-day") or a digit that belongs to a phrase: not a value
        if n.decimals == 0 and not n.percent and not n.signed and abs(n.value) < 10:
            continue                                   # "claim 1", "3 reasons": a counting word, not a stored value (it would "match" by chance)
        b, d = rb[(s, e)], rd.get((s, e))
        if b.status == "verified":
            v = NumberVerdict(n.raw, "verified_bundle", b.reason)
        elif d is not None and d.status == "verified":
            v = NumberVerdict(n.raw, "verified_store", d.reason)
        elif d is not None and d.status == "mismatch":
            v = NumberVerdict(n.raw, "contradicted", d.reason)
        elif _loose(n, ctx.bundle_items + day_items):
            v = NumberVerdict(n.raw, "loose", "equals some stored number; its quantity could not be resolved")
        elif _loose(n, ctx.later_items):
            v = NumberVerdict(n.raw, "later_only", "equals only a value dated after as_of (heuristic)")
        else:
            v = NumberVerdict(n.raw, "unverifiable", "")
        res.numbers.append(v)

    res.lookahead_number = any(n.status == "later_only" for n in res.numbers)
    res.invented = bool(res.invented_ids) or res.contradicted_numbers > 0
    found = bool(res.resolved_ids) or any(n.status in ("verified_bundle", "verified_store") for n in res.numbers)
    if res.invented:
        res.status = "contradicted"
    elif res.lookahead_ids or res.lookahead_date:
        res.status = "lookahead"
    elif found:
        res.status = "verified"
    elif any(n.status == "loose" for n in res.numbers):
        res.status = "loose"
    res.found_by_id = res.status == "verified" and bool(res.resolved_ids)
    res.found_by_number = res.status == "verified" and any(n.status in ("verified_bundle", "verified_store") for n in res.numbers)
    resolved_numbers = [n for n in res.numbers if n.status in ("verified_bundle", "verified_store", "contradicted")]
    res.fully_verified = res.status == "verified" and all(n.status in ("verified_bundle", "verified_store") for n in resolved_numbers)
    return res
