"""Numbers and dates in a claim, compared with the fields of the item the claim cites (the grounding check of Prompt 7 uses this; not wired in yet).

Rules (docs/faithfulness.md, grounding step 2):
  * a number matches a field when |claimed - field| <= tolerance_pct / 100 * max(|field|, 1e-9);
  * thousands separators, "%" and the suffixes k / m / bn / b / million / billion / lakh / crore are normalised first;
  * rounding is accepted too: "1.3 %" matches a field of 1.3199 because the claim's own precision is one decimal (match = "rounded"), but a claim with no
    decimals must also be within 5 % of the field, so "0", "1" or "5" do not match any field that happens to round to them;
  * a claimed number without a sign may match a field of the opposite sign ("fell 2.3 %" against -2.3): match = "sign_ignored", reported, not hidden;
  * the fields are the item's `value`, every entry of its `values`, and the numbers written in its text.

Before numbers are read, cited ids ("QS-PSX-OGDC-20261030-1", "OGDC-PRICE-2026-11-11"), names with digits ("KSE-100", "RSI(14)", "SMA20")
and dates are cut out, so they are never taken as claimed numbers. Durations ("20-day", "5 trading days") are listed apart and not checked: they
describe a window, not a value the item states.
"""

import re
from dataclasses import dataclass
from datetime import date

from app.schemas import EvidenceItem

_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}
_MONTHS.update({m[:3]: i for m, i in list(_MONTHS.items())})
_MONTHS["sept"] = 9

_ID = re.compile(r"\b[A-Z][A-Z0-9]+(?:-[A-Za-z0-9]+)+\b")                 # QS-PSX-OGDC-20261030-1, OGDC-PRICE-2026-11-11, KSE-100, MACRO-NEWS-72a18f3023
_NAME_WITH_DIGITS = re.compile(r"\b[A-Z]{2,}(?:\(\d+\)|\d+\b)")             # RSI(14), ATR(14), SMA20, KSE100
_TIME = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?")                      # 12:32:26, 2:18 PM: clock times are not values
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")
_MDY = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")
_NUM = re.compile(r"(?<![\w.])([+\-−]?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?:\s*(%|percent|per cent|k|m|bn|b|million|billion|lakh|crore)(?![\w]))?", re.I)
_DURATION = re.compile(r"^\s*-?\s*(?:day|days|week|weeks|month|months|year|years|session|sessions|trading[- ]days?|d)\b", re.I)
ROUNDING_CAP_PCT = 5.0
_SCALE = {"k": 1e3, "m": 1e6, "million": 1e6, "bn": 1e9, "b": 1e9, "billion": 1e9, "lakh": 1e5, "crore": 1e7}


@dataclass(frozen=True)
class ClaimNumber:
    raw: str
    value: float                  # scaled (1.5 m -> 1,500,000), unsigned if the claim has no sign
    signed: bool
    decimals: int
    percent: bool
    duration: bool                # "20-day", "5 trading days": a window, not checked


@dataclass(frozen=True)
class NumberCheck:
    number: ClaimNumber
    ok: bool
    field: str | None             # "value", a key of `values`, or "text" for a number written in the item's text
    field_value: float | None
    match: str | None             # "exact" | "tolerance" | "rounded" | "sign_ignored" | None
    skipped: bool = False         # durations


@dataclass(frozen=True)
class DateCheck:
    value: date
    ok: bool
    field: str | None


@dataclass(frozen=True)
class ClaimCheck:
    item_id: str
    numbers: tuple[NumberCheck, ...]
    dates: tuple[DateCheck, ...]

    @property
    def ok(self) -> bool:
        return all(n.ok or n.skipped for n in self.numbers) and all(d.ok for d in self.dates)

    @property
    def loose(self) -> list[NumberCheck]:
        """Matches that needed rounding or ignored a sign: ok, but weaker than an exact or within-tolerance match (Prompt 7 may count them)."""
        return [n for n in self.numbers if n.ok and n.match in ("rounded", "sign_ignored")]

    @property
    def mismatches(self) -> list[NumberCheck | DateCheck]:
        return [n for n in self.numbers if not (n.ok or n.skipped)] + [d for d in self.dates if not d.ok]


_LOOKALIKES = str.maketrans({"‐": "-", "‑": "-", " ": " ", " ": " ", " ": " "})


def normalise_text(text: str) -> str:
    """One character for one: the hyphens and spaces a model writes that look like the ASCII ones ("1‑day" with a non-breaking hyphen U+2011, "2026‑10‑20", no-break
    spaces) become the ASCII ones, so durations, dates and numbers are read the same. Found on the first real debate (Prompt 6): gpt-oss-120b writes U+2011."""
    return text.translate(_LOOKALIKES)


def _blank(pattern: re.Pattern, text: str) -> str:
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


def extract_dates(text: str) -> list[date]:
    """ISO dates (2026-10-30) and "30 October 2026" / "Oct 30, 2026" forms, in order of appearance. Dates without a year are not read."""
    text = _blank(_ID, normalise_text(text))          # a date inside a cited id ("OGDC-PRICE-2026-11-11") is the id's, not a claim
    found: list[tuple[int, date]] = []
    for rx, order in ((_ISO, "ymd"), (_DMY, "dmy"), (_MDY, "mdy")):
        for m in rx.finditer(text):
            try:
                if order == "ymd":
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                elif order == "dmy":
                    d = date(int(m.group(3)), _MONTHS[m.group(2).lower()], int(m.group(1)))
                else:
                    d = date(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)))
            except (KeyError, ValueError):
                continue
            found.append((m.start(), d))
    return [d for _, d in sorted(found)]


def _strip_dates(text: str) -> str:
    for rx in (_ISO, _DMY, _MDY):
        text = _blank(rx, text)
    return text


def extract_numbers(text: str) -> list[ClaimNumber]:
    """Numbers in `text` after ids, names with digits and dates are cut out."""
    return [n for n, _, _ in extract_numbers_located(text)]


def extract_numbers_located(text: str) -> list[tuple[ClaimNumber, int, int]]:
    """Like `extract_numbers`, with each number's span (start, end) in `normalise_text(text)` (same length as `text`, so the spans index either).
    Prompt 7b: the numeric-role check needs to know which words stand next to a number."""
    clean = _strip_dates(_blank(_TIME, _blank(_NAME_WITH_DIGITS, _blank(_ID, normalise_text(text)))))
    out: list[tuple[ClaimNumber, int, int]] = []
    for m in _NUM.finditer(clean):
        sign, whole, frac, suffix = m.group(1), m.group(2), m.group(3) or "", (m.group(4) or "").lower()
        before = clean[max(0, m.start() - 2):m.start()]
        if not sign and len(before) == 2 and before[1] == "-" and before[0].isalpha():     # a hyphen glued to a word ("ex-2"): part of a name
            continue
        value = float(whole.replace(",", "") + frac)
        percent = suffix in ("%", "percent", "per cent")
        if suffix in _SCALE:
            value *= _SCALE[suffix]
        negative = sign in ("-", "−")
        duration = not suffix and bool(_DURATION.match(clean[m.end():m.end() + 16]))
        raw = m.group(0)
        out.append((ClaimNumber(raw=raw.strip(), value=-value if negative else value, signed=bool(sign),
                                decimals=len(frac) - 1 if frac else 0, percent=percent, duration=duration),
                    m.start(), m.start() + len(raw.rstrip())))
    return out


def numeric_fields_of(item: EvidenceItem) -> dict[str, float]:
    """The item's own numbers: `value` and every entry of `values`."""
    out: dict[str, float] = {}
    if item.value is not None:
        out["value"] = float(item.value)
    for k, v in (item.values or {}).items():
        out[k] = float(v)
    return out


def text_numbers_of(item: EvidenceItem) -> list[float]:
    return [n.value for n in extract_numbers(item.text) if not n.duration]       # "1-day", "20-day": windows, not values


def item_dates(item: EvidenceItem) -> dict[str, date]:
    """Dates the item states: its own date, publication day and every date in its text or short date-valued details."""
    out: dict[str, date] = {"date": item.date}
    if item.published_at is not None:
        out["published_at"] = item.published_at.date()
    for k, v in (item.details or {}).items():
        if isinstance(v, str) and len(v.strip()) <= 10:
            ds = extract_dates(v)
            if len(ds) == 1:
                out[f"details.{k}"] = ds[0]
    for n, d in enumerate(extract_dates(item.text)):
        out.setdefault(f"text.{n}", d)
    return out


def _match(n: ClaimNumber, field: float, tol: float) -> str | None:
    q = n.value
    if q == field:
        return "exact"
    if abs(q - field) <= tol / 100 * max(abs(field), 1e-9):
        return "tolerance"
    if round(field, n.decimals) == q and (n.decimals >= 1 or abs(q - field) <= ROUNDING_CAP_PCT / 100 * abs(field)):
        return "rounded"
    if not n.signed and field < 0 and _match(n, -field, tol):          # the same rules against the field's magnitude
        return "sign_ignored"
    return None


def check_number(n: ClaimNumber, fields: dict[str, float], text_values: list[float], tolerance_pct: float = 1.0) -> NumberCheck:
    if n.duration:
        return NumberCheck(n, True, None, None, None, skipped=True)
    for name, v in fields.items():                       # named fields first, in their own order, so the report names the field
        how = _match(n, v, tolerance_pct)
        if how:
            return NumberCheck(n, True, name, v, how)
    for v in text_values:
        how = _match(n, v, tolerance_pct)
        if how:
            return NumberCheck(n, True, "text", v, how)
    return NumberCheck(n, False, None, None, None)


def check_claim(claim: str, item: EvidenceItem, tolerance_pct: float = 1.0) -> ClaimCheck:
    """Every number and every dated (with a year) date in `claim` against the cited item. A claim with no number and no date is `ok`
    (whether it is grounded at all is a question of citing, not of numbers)."""
    fields, texts, dates = numeric_fields_of(item), text_numbers_of(item), item_dates(item)
    numbers = tuple(check_number(n, fields, texts, tolerance_pct) for n in extract_numbers(claim))
    checks = []
    for d in extract_dates(claim):
        name = next((k for k, v in dates.items() if v == d), None)
        checks.append(DateCheck(d, name is not None, name))
    return ClaimCheck(item.id, numbers, tuple(checks))
