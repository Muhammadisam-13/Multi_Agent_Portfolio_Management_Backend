# Copied from Multi_Agent_Portfolio_Management_Backend/mizan/fetcher/results_table.py (commit ac2b73f), adapted:
# mizan.* -> app.*, FetchConfig -> Settings plus a live flag, ticker names come from the universe file (names) instead of
# data/ticker_names.json, EvidenceItem(type=) -> kind="filing" with value = EPS, `values`, `details` (payout, book closure, AGM,
# ex-dividend date) and published_at; rows with no figures become kind="announcement". New: payout parsing and the ex-date rule.
"""PSX financial results table -> EvidenceItems of kind "filing" (D29).

Source: https://www.psx.com.pk/psx/announcement/financial-announcements, a static HTML table (plain GET, no JavaScript),
newest first, one date header row per day, then one row per filing with 9 cells. It lists company NAMES, not tickers: names
are matched exactly (after dropping punctuation and "Limited" / "Company" / "The") against the universe file's `names`.

Payout cell ("60% (F) (D)", "32.50%(iii) (D)"): the text is stored verbatim; the percentages are stored by kind using an
ASSUMED legend (PSX shows none): D cash dividend, B bonus shares, R right shares, F final, i / ii / iii interim. A percentage is
of the share's face value, which this table does not give, so no per-share amount is computed here (the PDF, when downloaded,
may state "Rs. x per share"). Book closure "09/10/2026 - 16/10/2026" becomes `book_closure_start` / `book_closure_end`. The
ex-dividend date is NOT shown by this table: it is derived (see `ex_date_from_closure`), labelled as derived, never presented as shown.
Consolidated (CS) and unconsolidated (UCS) rows are both kept and labelled; a posting repeated within the same minute is dropped.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Sequence

from bs4 import BeautifulSoup

from app.core.config import Settings
from app.data.fetch.cache import PageCache, load_cached
from app.data.fetch.client import PoliteClient
from app.data.fetch.errors import CacheMiss, StructureChangedError
from app.data.qual.aliases import _phrase
from app.data.quant.calendar import TradingCalendar
from app.data.tickers import Universe
from app.schemas import PKT, EvidenceItem

URL = "https://www.psx.com.pk/psx/announcement/financial-announcements"
NAMESPACE = "financial_announcements"
SOURCE = "psx_results"
RESULTS_TIMEOUT_S = 90        # the page is large and slow: it timed out at 30 s once and loaded at 90 s (2026-11-12)

EXPECTED_HEADERS = [
    "company", "time", "year ended", "dividend", "profit / (loss) before",
    "profit / (loss) after", "eps", "annual general meeting", "closure of share transfer books",
]
PERIOD_LABELS = {"YR": "year ended", "HYR": "half year ended", "IQ": "first quarter ended", "IIIQ": "third quarter ended"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
EX_DATE_RULE = "derived: the last PSX trading day before the book closure starts (not shown by PSX; see docs/data-sources.md)"


@dataclass(frozen=True)
class ResultRow:
    company: str
    day: date
    time: str
    period: str
    dividend: str
    profit_before_tax: str
    profit_after_tax: str
    eps: str
    agm: str
    book_closure: str


@dataclass
class ResultsOut:
    items: list[EvidenceItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unmatched: Counter = field(default_factory=Counter)      # company names in the window with no ticker (reported, not guessed)
    missing: list[str] = field(default_factory=list)


# --- parsing ------------------------------------------------------------------

def parse_results_page(html: str, max_skipped_fraction: float = 0.05) -> tuple[list[ResultRow], list[str]]:
    """Return (rows, problems). Raises StructureChangedError if the page no longer fits."""
    soup = BeautifulSoup(html, "html.parser")
    table = next((t for t in soup.find_all("table") if _header_cells(t)[:1] == ["company"]), None)
    if table is None:
        raise StructureChangedError("no results table (first header cell 'Company') found")
    headers = _header_cells(table)
    if len(headers) != len(EXPECTED_HEADERS) or any(not h.startswith(e) for h, e in zip(headers, EXPECTED_HEADERS)):
        raise StructureChangedError(f"results table columns changed: {headers}")

    rows, problems, current_day = [], [], None
    for tr in table.find_all("tr"):
        h4 = tr.find("h4")
        if h4 is not None:
            text = h4.get_text(strip=True)
            try:
                current_day = datetime.strptime(text, "%b %d, %Y").date()
            except ValueError:
                raise StructureChangedError(f"unreadable date header: {text!r}")
            continue
        cells = [" ".join(td.get_text(" ", strip=True).split()) for td in tr.find_all("td")]
        if not cells or cells[0].lower() == "company":
            continue
        if len(cells) != 9 or current_day is None:
            problems.append(f"skipped row ({len(cells)} cells, date header {'seen' if current_day else 'missing'}): {' | '.join(cells)[:100]}")
            continue
        rows.append(ResultRow(cells[0], current_day, *cells[1:]))
    if not rows:
        raise StructureChangedError("results table has no data rows")
    if len(problems) / (len(rows) + len(problems)) > max_skipped_fraction:
        raise StructureChangedError(f"{len(problems)} of {len(rows) + len(problems)} rows unreadable")
    return rows, problems


def _header_cells(table) -> list[str]:
    first = table.find("tr")
    if first is None:
        return []
    return [" ".join(c.get_text(" ", strip=True).lower().split()) for c in first.find_all(["td", "th"])]


def drop_repeated_postings(rows: Sequence[ResultRow]) -> tuple[list[ResultRow], list[ResultRow]]:
    """Drop rows identical to an earlier row on the same day in every field except the time. Returns (kept, dropped)."""
    seen, kept, dropped = set(), [], []
    for row in sorted(rows, key=lambda r: (r.day, r.time)):
        key = (row.company, row.day, row.period, row.dividend, row.profit_before_tax, row.profit_after_tax, row.eps, row.agm, row.book_closure)
        (dropped if key in seen else kept).append(row)
        seen.add(key)
    return kept, dropped


def name_map(universe: Universe) -> dict[tuple[str, ...], str]:
    """{name as a token phrase: ticker} from the universe file's `names` (exact company names only, no aliases)."""
    out: dict[tuple[str, ...], str] = {}
    for s in universe.stocks:
        for n in s.names:
            ph = _phrase(n)
            if out.get(ph, s.ticker) != s.ticker:
                raise ValueError(f"company name {n!r} is mapped to both {out[ph]} and {s.ticker}")
            out[ph] = s.ticker
    return out


# --- numbers and payout facts ---------------------------------------------------

def parse_number(cell: str) -> float | None:
    """'259,134.869 (UCS)' -> 259134.869; '(15.200) (UCS)' -> -15.2 (parentheses = loss); '-' -> None."""
    v = re.sub(r"\s*\((?:UCS|CS)\)\s*$", "", cell).strip()
    if v in ("", "-"):
        return None
    neg = v.startswith("(") and v.endswith(")")
    v = v.strip("()").replace(",", "")
    try:
        x = float(v)
    except ValueError:
        return None
    return -x if neg else x


def _slash_date(text: str) -> date | None:
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", text.strip())
    if not m:
        return None
    try:
        return date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        return None


_PAYOUT = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*((?:\(\s*[A-Za-z]+\s*\)\s*)*)")


def parse_payout(text: str) -> dict[str, float | str]:
    """Percentages by kind from a payout cell, using the assumed legend. {} when the cell is '-' or has no percentage."""
    out: dict[str, float | str] = {}
    for m in _PAYOUT.finditer(text):
        pct = float(m.group(1))
        codes = {c.strip().lower() for c in re.findall(r"\(\s*([A-Za-z]+)\s*\)", m.group(2))}
        kind = "cash" if "d" in codes else "bonus" if "b" in codes else "right" if "r" in codes else "unspecified"
        key = f"dividend_{kind}_pct" if kind in ("cash", "unspecified") else f"{kind}_pct"
        out[key] = round(float(out.get(key, 0.0)) + pct, 6)
        if codes & {"f"}:
            out["payout_stage"] = "final"
        elif codes & {"i", "ii", "iii", "iv"}:
            out["payout_stage"] = "interim " + sorted(codes & {"i", "ii", "iii", "iv"})[0]
    return out


def parse_closure(text: str) -> tuple[date, date] | None:
    m = re.fullmatch(r"\s*(\d{1,2}/\d{1,2}/\d{4})\s*-\s*(\d{1,2}/\d{1,2}/\d{4})\s*", text)
    if not m:
        return None
    a, b = _slash_date(m[1]), _slash_date(m[2])
    return (a, b) if a and b and a <= b else None


def ex_date_from_closure(closure_start: date, calendar: TradingCalendar | None) -> date:
    """The last PSX trading day before the book closure starts. Derived, not shown (EX_DATE_RULE); checked in docs."""
    days = calendar.days if calendar else []
    prior = [d for d in days if d < closure_start]
    if prior and (closure_start - prior[-1]).days <= 6:
        return prior[-1]
    d = closure_start
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def parse_period(raw: str) -> tuple[date, str] | None:
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})\((YR|HYR|IQ|IIIQ)\)", raw.strip())
    if not m:
        return None
    try:
        return date(int(m[3]), int(m[2]), int(m[1])), m[4]
    except ValueError:
        return None


def _basis(row: ResultRow) -> str:
    for value in (row.profit_after_tax, row.profit_before_tax):
        m = re.search(r"\((UCS|CS)\)", value)
        if m:
            return "consolidated" if m[1] == "CS" else "unconsolidated"
    return "unspecified"


def _clock(row: ResultRow) -> time | None:
    try:
        return datetime.strptime(row.time.strip(), "%H:%M:%S").time()
    except ValueError:
        return None


def row_to_item(row: ResultRow, ticker: str, calendar: TradingCalendar | None = None) -> EvidenceItem:
    period = parse_period(row.period)
    basis = _basis(row)
    clock = row.time.replace(":", "")
    pbt, pat, eps = (parse_number(row.profit_before_tax), parse_number(row.profit_after_tax), parse_number(row.eps))
    has_figures = any(v is not None for v in (pbt, pat, eps))
    announced = f"{ticker} announced on {row.day.isoformat()} at {row.time}"
    pub = datetime.combine(row.day, _clock(row), tzinfo=PKT) if _clock(row) else None
    details: dict = {"time": row.time, "basis": basis, "period_raw": row.period}
    values: dict[str, float] = {}

    if period is None and not has_figures:
        kind, item_id = "announcement", f"{ticker}-NOTICE-{row.day.isoformat()}-{clock}"
        text = f"{announced} a corporate notice with no financial figures."
        details["title"] = "Corporate notice (no financial figures)"
        details["title_class"] = "agm_egm" if row.agm != "-" else "dividend_or_bonus" if row.dividend != "-" else "other"
    else:
        kind = "filing"
        code = f"{period[0].strftime('%Y%m%d')}{period[1]}" if period else "NOPERIOD"
        item_id = f"{ticker}-RESULT-{row.day.isoformat()}-{code}-{basis.upper()}-{clock}"
        label = (f"{PERIOD_LABELS[period[1]]} {period[0].day} {MONTHS[period[0].month - 1]} {period[0].year}" if period
                 else f"period '{row.period}'")
        text = f"{announced} its financial results for the {label} ({basis}):"
        parts = []
        for name, v, unit in (("profit before taxation", pbt, "million"), ("profit after taxation", pat, "million")):
            if v is not None:
                parts.append(f"{name} {'(loss) of ' if v < 0 else ''}Rs {abs(v):,.3f} {unit}")
        if eps is not None:
            parts.append(f"earnings per share {'(loss per share) of ' if eps < 0 else ''}Rs {abs(eps):.2f}")
        text += " " + (", ".join(parts) if parts else "no profit figures given") + "."
        details["title"] = f"Financial results, {label} ({basis})"
        details["title_class"] = "financial_results"
        if period:
            details["period_end"] = period[0].isoformat()
            details["period_type"] = period[1]
        if pbt is not None:
            values["profit_before_tax_mn"] = pbt
        if pat is not None:
            values["profit_after_tax_mn"] = pat
        if eps is not None:
            values["eps"] = eps

    if row.dividend != "-":
        text += f" Dividend/bonus/right as announced: {row.dividend}."
        details["dividend_text"] = row.dividend
        payout = parse_payout(row.dividend)
        for k, v in payout.items():
            (details if isinstance(v, str) else values)[k] = v
        details["payout_legend"] = "assumed: D cash, B bonus, R right, F final, i/ii/iii interim (PSX shows no legend)"
    if row.agm != "-":
        text += f" Annual/extraordinary general meeting: {row.agm}."
        m = re.fullmatch(r"(\S+?)\s*(?:\((\w+)\))?", row.agm.strip())
        d = _slash_date(m[1]) if m else None
        details["agm_text"] = row.agm
        if d:
            details["agm_date"] = d.isoformat()
            if m[2]:
                details["agm_kind"] = m[2]
    if row.book_closure != "-":
        text += f" Share transfer books closed: {row.book_closure}."
        details["book_closure_text"] = row.book_closure
        closure = parse_closure(row.book_closure)
        if closure:
            details["book_closure_start"], details["book_closure_end"] = closure[0].isoformat(), closure[1].isoformat()
            if row.dividend != "-" and parse_payout(row.dividend):
                ex = ex_date_from_closure(closure[0], calendar)
                details["ex_dividend_date"] = ex.isoformat()
                details["ex_dividend_date_basis"] = EX_DATE_RULE
                text += f" Ex-dividend date (derived, not shown by PSX): {ex.isoformat()}."

    return EvidenceItem(id=item_id, ticker=ticker, source=SOURCE, source_url=URL, kind=kind, date=row.day, text=text,
                        value=eps if kind == "filing" else None, values=values or None, credibility=1.0,
                        published_at=pub, details=details)


# --- the fetcher --------------------------------------------------------------

class PsxResults:
    name = SOURCE

    def __init__(self, settings: Settings, client: PoliteClient, cache_root: Path, live: bool, universe: Universe,
                 calendar: TradingCalendar | None = None, now: datetime | None = None):
        self.now = now
        self.settings, self.client, self.live, self.universe = settings, client, live, universe
        self.cache = PageCache(Path(cache_root) / "psx")
        self.calendar = calendar

    def collect(self, tickers: Sequence[str], start: date, end: date) -> ResultsOut:
        out = ResultsOut()
        try:
            page, warning = load_cached(NAMESPACE, URL, self.settings, self.live, self.cache,
                                        fetch=lambda: self.client.get_text(URL, timeout=RESULTS_TIMEOUT_S), validate=parse_results_page, now=self.now)
        except CacheMiss as exc:
            out.missing.append(f"results table: {exc}")
            return out
        if warning:
            out.warnings.append(warning)
        rows, problems = parse_results_page(page.text)
        out.warnings += problems
        rows, repeats = drop_repeated_postings(rows)
        names = name_map(self.universe)
        wanted = {t.upper() for t in tickers}
        for r in repeats:
            if names.get(_phrase(r.company)) in wanted:
                out.warnings.append(f"dropped repeated posting: {r.company}, {r.day} {r.time} (identical to an earlier row)")
        for r in rows:
            if not start <= r.day <= end:
                continue
            ticker = names.get(_phrase(r.company))
            if ticker is None:
                out.unmatched[r.company] += 1
                continue
            if ticker in wanted:
                out.items.append(row_to_item(r, ticker, self.calendar))
        ids = Counter(i.id for i in out.items)
        if any(n > 1 for n in ids.values()):
            raise StructureChangedError(f"duplicate evidence ids from the results table: {[i for i, n in ids.items() if n > 1][:3]}")
        out.warnings.append(f"results table fetched {page.fetched_utc.isoformat()}: {len(rows)} rows from "
                            f"{min(r.day for r in rows)} to {max(r.day for r in rows)}")
        return out
