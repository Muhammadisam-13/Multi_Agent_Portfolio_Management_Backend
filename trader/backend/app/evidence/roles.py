"""Numeric roles: which QUANTITY a number in a claim is attached to, and whether it equals THAT field of the cited item (Prompt 7b, D37).

Prompt 7 found that a wrong statement made of right numbers ("a 5-day return of +0.19%" when 0.19 is the 1-day return) passed every rule, because a number only
had to match SOME field of a cited item (`claims.check_number`). This module closes that gap for the quantities it knows:

  1. A small alias table (`ALIASES`) maps phrases ("5-day return", "RSI", "volume z-score", "52-week low", "90th percentile", "EPS", "dividend" ...) to the
     evidence field names that hold the quantity, per kind of item (indicator, base rate, price context, macro, filing, signal card).
  2. For every number in the claim (durations and dates are not numbers here) the nearest phrase that belongs to it is found by fixed, written-down rules:
       A  phrase, then the number ("a 1-day return of +0.19%", "RSI(14) is 71.4"): at most 40 characters between, no clause punctuation (, ; . ! ?), no
          other number between, no conjunction ("and", "but", "while" ...);
       B  number, then phrase ("+0.92% above its 20-day SMA", "48.8% of windows were up"): at most 30 characters between, only connector words
          (above, below, from, of, the, its, is, have ...), no other number between.
     The closest candidate wins; a candidate whose quantity no cited item holds loses to a farther one that some cited item holds ("the KSE-100 closed at
     166,409": "closed at" is nearer but the KSE-100 item holds no 'close', so the number is the KSE-100 level).
  3. The number must equal that quantity's field of a cited item (same tolerance and rounding rules as `claims.check_number`). Results, per number:
       verified      equals the field named by the phrase
       mismatch      a cited item holds that quantity and the number is not it (the reason says what the number does equal, when it equals another field)
       unverifiable  the phrase names a quantity that no cited item holds (the role cannot be checked; NOT counted as a pass)
       unknown       no quantity word is attached to the number ("role unknown": NOT counted as a pass; the surrounding words are reported)
  Only `mismatch` lowers a score. `unknown` and `unverifiable` are listed as notes and counted, so the share of numbers that were actually role-checked is visible.

What it cannot do: it knows only the quantities in the table; a phrase it does not know leaves its number "unknown"; a number whose own phrase is further away
than the rules allow is "unknown"; two phrases for different quantities in one clause can attach a number to the wrong one (the nearest wins); it does not read
what a number MEANS (a correct 5-day return used for a wrong conclusion passes). See docs/faithfulness.md.
"""

import re
from dataclasses import dataclass, field

from app.evidence.claims import ClaimNumber, check_number, extract_numbers_located, normalise_text, numeric_fields_of, text_numbers_of
from app.schemas import EvidenceItem

MAX_GAP_A = 40
MAX_GAP_B = 30
_CLAUSE = re.compile(r"[,;!?]|\.(?=\s|$)")
_CONJ = re.compile(r"\b(and|but|while|whereas|or|versus|which|because|although|though|however|so|yet)\b", re.I)
_B_WORDS = {"above", "below", "over", "under", "from", "vs", "versus", "than", "to", "of", "the", "its", "their", "his", "her", "a", "an", "at", "by", "away", "off",
            "up", "down", "higher", "lower", "more", "less", "near", "is", "are", "was", "were", "have", "has", "had", "been", "occurred", "occur", "occurs", "as",
            "in", "on", "only", "just", "still", "also", "now", "then", "pkr", "usd", "points", "pts", "percent"}
_WORD = re.compile(r"[A-Za-z]+")


@dataclass(frozen=True)
class Binding:
    """Where a quantity sits in one kind of item: `item_id` is a regex searched in the item's id; `fields` are keys of `item.values` (or "value"); `text` is a regex
    with one numeric group read from the item's text when no field holds the number; `scales` multiplies a field (a profit in millions is also written in full)."""

    item_id: str
    fields: tuple[str, ...] = ()
    text: str | None = None
    scales: tuple[float, ...] = (1.0,)


@dataclass(frozen=True)
class Quantity:
    key: str
    label: str
    phrases: tuple[str, ...]
    bindings: tuple[Binding, ...]
    percent: bool | None = None            # True: only a number written with % can be this quantity; False: only one written without; None: either


def _q(key, label, phrases, bindings, percent=None) -> Quantity:
    return Quantity(key, label, tuple(phrases), tuple(bindings), percent)


IND, BASE, PXCTX, PRICE, CARD, QSUM, RESULT = r"-IND-", r"-BASERATE-", r"-PXCTX-", r"-PRICE-", r"^QS-", r"^QSUM-", r"-RESULT-"
_VS_PREV = r"([+\-−]?\d[\d,]*(?:\.\d+)?)\s*%\s+vs previous close"
_WIN = r"(?:the |all |past |historical )*(?:\d+[- ]day )?(?:windows|periods)"
_NOUN = r"(?: \d+[- ]day)?(?: returns?| moves?| changes?| declines?| gains?| upside| downside| rises?| falls?| drops?)?"      # "median 5-day move", "90th percentile upside"

ALIASES: tuple[Quantity, ...] = (
    _q("ret_1d", "1-day return", [r"(?:1|one)[- ]day (?:returns?|gain|move|change|performance|rise|fall|decline|drop)"], [Binding(IND, ("ret_1d",))]),
    _q("ret_5d", "5-day return", [r"(?:5|five)[- ]day (?:returns?|gain|move|change|performance|rise|fall|decline|drop)"], [Binding(IND, ("ret_5d",))]),
    _q("ret_20d", "20-day return", [r"(?:20|twenty)[- ]day (?:returns?|gain|move|change|performance|rise|fall|decline|drop)"],
       [Binding(IND, ("ret_20d",)), Binding(PXCTX, ("change_pct",))]),
    _q("rel_strength_20d", "20-day return minus KSE-100", [r"(?:20[- ]day )?(?:return )?minus (?:the )?KSE-?100", r"relative strength(?! index)(?: vs\.? (?:the )?KSE-?100)?",
                                                           r"(?:out|under)perform\w* (?:the )?(?:KSE-?100|index|market) by"], [Binding(IND, ("rel_strength_20d",))]),
    _q("vol_20d", "20-day volatility", [r"(?:20[- ]day )?(?:daily )?(?:price )?volatility", r"daily (?:std|standard deviation)"], [Binding(IND, ("vol_20d",))]),
    _q("atr", "ATR", [r"\bATR\b(?:\(\d+\))?", r"average true range"], [Binding(IND, ("atr_14", "atr_14_pct"))]),
    _q("rsi", "RSI", [r"\bRSI\b(?:\(\d+\))?", r"relative strength index"], [Binding(IND, ("rsi_14",))]),
    _q("sma_20", "gap to the 20-day SMA", [r"(?:20[- ]day (?:SMA|simple moving average|moving average|MA|average))", r"\bSMA[- ]?20\b"], [Binding(IND, ("sma_20_gap_pct", "sma_20"))]),
    _q("sma_50", "gap to the 50-day SMA", [r"(?:50[- ]day (?:SMA|simple moving average|moving average|MA|average))", r"\bSMA[- ]?50\b"], [Binding(IND, ("sma_50_gap_pct", "sma_50"))]),
    _q("volume_z", "volume z-score", [r"volume[- ]z[- ]?scores?", r"z[- ]?scores? (?:of|for|in) (?:the )?volume", r"volume (?:spike|surge)", r"z[- ]?scores?"],
       [Binding(IND, ("volume_z_20",))]),
    _q("traded_value", "20-day median traded value", [r"(?:20[- ]day )?median (?:daily )?traded value", r"traded value"], [Binding(IND, ("median_value_20",))]),
    _q("dist_52w_high", "distance from the 52-week high", [r"52[- ]week high"], [Binding(IND, ("dist_52w_high_pct",))]),
    _q("dist_52w_low", "distance from the 52-week low", [r"52[- ]week low"], [Binding(IND, ("dist_52w_low_pct",))]),
    _q("gap", "overnight gap", [r"overnight gap", r"opening gap", r"gap (?:up|down)"], [Binding(IND, ("gap_pct",))]),
    _q("close", "close", [r"closing price", r"closed at", r"closes at", r"closing at", r"last close", r"close price", r"close (?:of|at)", r"at the close", r"(?:share|stock) price"],
       [Binding(IND, ("close",)), Binding(PXCTX, ("close",)), Binding(PRICE, ("value",))]),
    _q("pxctx_high", "highest close of the window", [r"(?:20[- ]day|period|recent) high", r"highest close"], [Binding(PXCTX, ("high_close",))]),
    _q("pxctx_low", "lowest close of the window", [r"(?:20[- ]day|period|recent) low", r"lowest close"], [Binding(PXCTX, ("low_close",))]),
    _q("p10", "10th percentile", [r"10th[- ]percentile", r"tenth percentile", r"\bp10\b", r"bottom decile"], [Binding(BASE, ("p10_pct",))]),
    _q("p90", "90th percentile", [r"90th[- ]percentile", r"ninetieth percentile", r"\bp90\b", r"top decile"], [Binding(BASE, ("p90_pct",))]),
    _q("median", "median", [rf"median{_NOUN}"], [Binding(BASE, ("p50_pct",))]),
    _q("std", "standard deviation", [r"standard[- ]deviation", r"std\.? dev\.?", r"\bsigma\b"], [Binding(BASE, ("std_pct",))]),
    _q("share_up", "share of up windows", [r"share of up[- ](?:windows|periods)", rf"(?:of|in) {_WIN}(?: were| that were| ended| finished| closed)?(?: up)?", r"up[- ]windows"],
       [Binding(BASE, ("share_up_pct",))], percent=True),
    _q("card_move", "card expected move", [r"expected (?:\d[- ]day )?move"], [Binding(CARD, ("expected_move_1d_pct", "expected_move_2d_pct", "expected_move_5d_pct"))]),
    _q("qual_score", "qualitative score", [r"qualitative (?:summary )?score", r"qual(?:itative)? score"], [Binding(QSUM, ("qual_score",))]),
    _q("attention_z", "attention z-score", [r"attention z[- ]?(?:score)?"], [Binding(QSUM, ("attention_z",))]),
    _q("eps", "EPS", [r"\bEPS\b", r"earnings per share"], [Binding(RESULT, ("eps",))]),
    _q("pat", "profit after tax", [r"profit after tax(?:ation)?", r"\bPAT\b", r"net profit"], [Binding(RESULT, ("profit_after_tax_mn",), scales=(1.0, 1e6))]),
    _q("pbt", "profit before tax", [r"profit before tax(?:ation)?", r"\bPBT\b"], [Binding(RESULT, ("profit_before_tax_mn",), scales=(1.0, 1e6))]),
    _q("dividend", "cash dividend", [r"(?:cash |interim |final )?dividend(?: payout| of)?", r"dividend/bonus/right"], [Binding(RESULT, ("dividend_cash_pct",))]),
    # market-level items: the level (written without %) and the change vs the previous close (written with %, read from the item's text)
    _q("kse100_level", "KSE-100 level", [r"KSE-?100(?: index)?"], [Binding(r"MACRO-KSE100-", ("value",))], percent=False),
    _q("kse100_change", "KSE-100 change", [r"KSE-?100(?: index)?"], [Binding(r"MACRO-KSE100-", text=_VS_PREV)], percent=True),
    _q("ogti_level", "Oil & Gas index level", [r"oil\s*(?:&|and)\s*gas(?: tradable)?(?: index)?", r"\bOGTI\b"], [Binding(r"MACRO-OGTI-", ("value",))], percent=False),
    _q("ogti_change", "Oil & Gas index change", [r"oil\s*(?:&|and)\s*gas(?: tradable)?(?: index)?", r"\bOGTI\b"], [Binding(r"MACRO-OGTI-", text=_VS_PREV)], percent=True),
    _q("bkti_level", "banking index level", [r"banking(?: tradable)? index", r"\bBKTI\b"], [Binding(r"MACRO-BKTI-", ("value",))], percent=False),
    _q("bkti_change", "banking index change", [r"banking(?: tradable)? index", r"\bBKTI\b"], [Binding(r"MACRO-BKTI-", text=_VS_PREV)], percent=True),
    _q("brent", "Brent crude", [r"brent(?: crude)?(?: oil)?(?: price)?"], [Binding(r"MACRO-BRENT-", ("value",))]),
    _q("usdpkr", "USD/PKR", [r"USD\s*/\s*PKR(?: exchange rate| rate)?", r"PKR per (?:US )?(?:dollar|USD)"], [Binding(r"MACRO-USDPKR-", ("value",))]),
    _q("us10y", "US 10-year yield", [r"(?:US |U\.S\. )?10[- ]?(?:yr|year)(?: treasury)?(?: yield)?", r"treasury yield"], [Binding(r"MACRO-US10Y-", ("value",))]),
    _q("usd_broad", "broad dollar index", [r"(?:broad )?(?:US )?dollar index"], [Binding(r"MACRO-USD_BROAD-", ("value",))]),
    _q("tone", "GDELT tone", [r"(?:GDELT )?(?:average )?tone", r"sentiment score"], [Binding(r"MACRO-TONE-", ("tone",))]),
)
BY_KEY = {q.key: q for q in ALIASES}
_COMPILED = [(q, re.compile(r"(?<![\w])(?:" + "|".join(q.phrases) + r")(?![\w])", re.I)) for q in ALIASES]


@dataclass(frozen=True)
class Hit:
    quantity: Quantity
    start: int
    end: int
    text: str


def find_hits(text: str) -> list[Hit]:
    """Every alias phrase in `text` (already normalised); of overlapping hits the longest wins (so "20-day return minus KSE-100" is not also "20-day return")."""
    raw = [Hit(q, m.start(), m.end(), m.group(0)) for q, rx in _COMPILED for m in rx.finditer(text)]
    raw.sort(key=lambda h: (-(h.end - h.start), h.start))
    kept: list[Hit] = []
    for h in raw:
        clash = [k for k in kept if not (h.end <= k.start or h.start >= k.end)]
        if all(k.start == h.start and k.end == h.end for k in clash):         # same words for two quantities (an index level and its change): both stay
            kept.append(h)
    kept.sort(key=lambda h: (h.start, h.quantity.key))
    return kept


@dataclass(frozen=True)
class Candidate:
    hit: Hit
    gap: int
    side: str                                       # "A" phrase before the number, "B" number before the phrase
    between: tuple[Hit, ...] = ()                   # other phrases lying between this phrase and the number ("the KSE-100 closed at 166,409": "closed at" lies between)


def _number_between(a: int, b: int, numbers: list[tuple[ClaimNumber, int, int]]) -> bool:
    return any(not n.duration and s >= a and e <= b for n, s, e in numbers)


def _hits_between(a: int, b: int, hits: list[Hit], own: Hit) -> tuple[Hit, ...]:
    return tuple(h for h in hits if h.start >= a and h.end <= b and not (h.start == own.start and h.end == own.end))


def candidates_for(text: str, number_span: tuple[int, int], numbers: list[tuple[ClaimNumber, int, int]], hits: list[Hit], n: ClaimNumber) -> list[Candidate]:
    """The phrases a number may belong to, nearest first. A phrase with another number between it and this one is out; other PHRASES between are recorded
    (`between`) and decide only in `pick`: a nearer phrase that no cited item holds does not hide a farther one that one does."""
    s, e = number_span
    out: list[Candidate] = []
    for h in hits:
        if h.quantity.percent is not None and h.quantity.percent != n.percent:
            continue
        if h.end <= s:
            gap = text[h.end:s]
            if len(gap) <= MAX_GAP_A and not _CLAUSE.search(gap) and not _CONJ.search(gap) and not _number_between(h.end, s, numbers):
                out.append(Candidate(h, len(gap), "A", _hits_between(h.end, s, hits, h)))
        elif h.start >= e:
            gap = text[e:h.start]
            words = [w.lower() for w in _WORD.findall(gap)]
            if len(gap) <= MAX_GAP_B and not _CLAUSE.search(gap) and all(w in _B_WORDS for w in words) and not _number_between(e, h.start, numbers):
                out.append(Candidate(h, len(gap), "B", _hits_between(e, h.start, hits, h)))
    out.sort(key=lambda c: (c.gap, c.side))
    return out


# --- the item side ------------------------------------------------------------------------------

def _binding_values(b: Binding, item: EvidenceItem) -> list[tuple[str, float]]:
    """(field label, value) of this binding in this item; [] when the item is not of this kind."""
    if not re.search(b.item_id, item.id):
        return []
    out: list[tuple[str, float]] = []
    fields = numeric_fields_of(item)
    for f in b.fields:
        if f in fields:
            for sc in b.scales:
                out.append((f if sc == 1.0 else f"{f} x {sc:g}", fields[f] * sc))
    if b.text:
        for m in re.finditer(b.text, normalise_text(item.text)):
            try:
                out.append(("text", float(m.group(1).replace(",", "").replace("−", "-"))))
            except ValueError:
                continue
    return out


def quantity_values(q: Quantity, items: list[EvidenceItem]) -> list[tuple[str, str, float]]:
    """(item id, field label, value) of quantity `q` in every cited item that holds it."""
    return [(i.id, label, v) for i in items for b in q.bindings for label, v in _binding_values(b, i)]


def field_label(item: EvidenceItem, field_name: str) -> str:
    """A readable name for a field of an item: the quantity of the table that reads it, else the raw field name."""
    for q in ALIASES:
        for b in q.bindings:
            if field_name in b.fields and re.search(b.item_id, item.id):
                return q.label
    return field_name


# --- the check -----------------------------------------------------------------------------------

def pick(cands: list[Candidate], items: list[EvidenceItem]) -> tuple[Candidate, list[tuple[str, str, float]]]:
    """The candidate to use: the nearest one whose quantity some cited item holds and that has no held phrase of its own in between; else the nearest with no phrase
    in between (its quantity is then 'unverifiable'). Never empty: `cands` is not."""
    for c in cands:
        vals = quantity_values(c.hit.quantity, items)
        if vals and not any(quantity_values(b.quantity, items) for b in c.between):
            return c, vals
    direct = [c for c in cands if not c.between]
    return (direct[0] if direct else cands[0]), []


@dataclass
class RoleResult:
    number: ClaimNumber
    span: tuple[int, int]
    status: str                                     # verified | mismatch | unverifiable | unknown
    quantity: Quantity | None = None
    phrase: str = ""
    expected: list[tuple[str, str, float]] = field(default_factory=list)
    other: str | None = None                        # mismatch: what the number does equal
    context: str = ""                               # unknown: the words around it
    reason: str = ""


def _context(text: str, s: int, e: int, width: int = 28) -> str:
    return text[max(0, s - width):s].lstrip() + "[" + text[s:e] + "]" + text[e:e + width].rstrip()


def _equals_which(n: ClaimNumber, items: list[EvidenceItem], tol: float) -> str | None:
    for i in items:
        r = check_number(n, numeric_fields_of(i), [], tol)
        if r.ok and r.field not in (None, "text"):
            return f"{field_label(i, r.field)} ({r.field}) of {i.id}"
    return None


def check_roles(text: str, items: list[EvidenceItem], tol: float = 1.0, skip_unmatched: bool = True) -> list[RoleResult]:
    """Role result of every number of `text` against the cited `items`. With `skip_unmatched`, a number that matches no field at all is left out (the plain
    number check already fails it; reporting it twice would count one fault twice)."""
    text = normalise_text(text)
    numbers = extract_numbers_located(text)
    hits = find_hits(text)
    results: list[RoleResult] = []
    for n, s, e in numbers:
        if n.duration:
            continue
        if any(h.start <= s and e <= h.end for h in hits):          # a digit that is part of the phrase itself ("10-yr", "52-week")
            continue
        fields = [numeric_fields_of(i) for i in items]
        anywhere = any(check_number(n, f, text_numbers_of(i), tol).ok for f, i in zip(fields, items))
        if skip_unmatched and not anywhere:
            continue
        cands = candidates_for(text, (s, e), numbers, hits, n)
        if not cands:
            results.append(RoleResult(n, (s, e), "unknown", context=_context(text, s, e),
                                      reason=f"no quantity word is attached to {n.raw} ({_context(text, s, e)}): role unknown"))
            continue
        chosen, vals = pick(cands, items)
        q = chosen.hit.quantity
        if not vals:
            results.append(RoleResult(n, (s, e), "unverifiable", q, chosen.hit.text,
                                      reason=f"{n.raw} is attached to '{chosen.hit.text}' ({q.label}) but no cited item holds that quantity: role cannot be checked"))
            continue
        ok = None
        for iid, label, v in vals:
            if check_number(n, {label: v}, [], tol).ok:
                ok = (iid, label, v)
                break
        if ok:
            results.append(RoleResult(n, (s, e), "verified", q, chosen.hit.text, vals))
            continue
        other = _equals_which(n, items, tol)
        held = "; ".join(f"{label} = {v:g} in {iid}" for iid, label, v in vals[:3])
        results.append(RoleResult(n, (s, e), "mismatch", q, chosen.hit.text, vals, other,
                                  reason=f"{n.raw} is attached to '{chosen.hit.text}' ({q.label}) but the cited evidence has {held}"
                                         + (f"; {n.raw} equals {other}" if other else "")))
    return results
