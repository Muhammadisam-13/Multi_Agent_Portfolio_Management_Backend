# Copied from Multi_Agent_Portfolio_Management_Backend/mizan/fetcher/announcements.py (commit ac2b73f), adapted:
# mizan.* -> app.*, FetchConfig -> Settings plus an explicit live flag, EvidenceItem(type=) -> kind="announcement" with
# market, published_at, category (PSX's own tab on the company page), details and source_url = the PDF link; no document
# text goes into an item (D29: PSX terms; the text of a downloaded PDF stays in the git-ignored cache and only dated
# facts are taken from it); the fetcher reports per-ticker problems instead of stopping.
"""PSX company announcements (dps.psx.com.pk) -> EvidenceItems of kind "announcement". Decisions D3, D7, D29.

The list comes from `POST /announcements` (an HTML fragment: DATE | TIME | SYMBOL | NAME | TITLE | links), read through
DpsSession (the page's own token). That list has no category column. PSX shows its category on the company page
(`/company/<SYMBOL>`), whose announcements box has three tabs, "Financial Results", "Board Meetings" and "Others", each with
only the newest few rows. An announcement found in a tab gets that tab as `category`; an older one has no category (None),
because PSX does not show one for it. `details["title_class"]` is our own simple keyword class of the title, kept apart.
Item ids are the PSX document id (`OGDC-ANN-282420`); the date is the day PSX shows (Pakistan time), `published_at` adds the time.
"""

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Sequence

from bs4 import BeautifulSoup

from app.core.config import Settings
from app.data.fetch.cache import PageCache, load_cached
from app.data.fetch.client import PoliteClient
from app.data.fetch.dps_session import BASE, TOKEN_PAGE, DpsSession
from app.data.fetch.errors import BlockedError, CacheMiss, FetchError, StructureChangedError
from app.data.qual.pdf_extract import extract_pages
from app.data.qual.reports import is_periodic_report
from app.schemas import PKT, EvidenceItem

SOURCE = "psx_announcements"
EXPECTED_HEADERS = ["DATE", "TIME", "SYMBOL", "NAME", "TITLE"]
DOC_LINK = re.compile(r"/download/document/(\d+)\.pdf")
TAB_NAMES = ("Financial Results", "Board Meetings", "Others")

TITLE_CLASSES = [                                     # first match wins; plain keywords, easy to audit
    ("board_meeting", re.compile(r"board\s+meeting|meeting of (?:the )?board|board of directors", re.I)),
    ("financial_results", re.compile(r"financial results?|results? for the|quarterly report|annual report|half[- ]yearly report|"
                                     r"transmission of (?:annual|quarterly|half)", re.I)),
    ("dividend_or_bonus", re.compile(r"dividend|bonus|right (?:shares?|issue)|book closure|closure of (?:the )?share transfer|payout", re.I)),
    ("agm_egm", re.compile(r"general meeting|\bagm\b|\begm\b|\beogm\b", re.I)),
    ("material_information", re.compile(r"material information", re.I)),
]


def classify_title(title: str) -> str:
    return next((name for name, rx in TITLE_CLASSES if rx.search(title)), "other")


@dataclass(frozen=True)
class AnnouncementRow:
    day: date
    time: str
    symbol: str
    name: str
    title: str
    doc_id: str | None
    tags_at_fetch: tuple[str, ...] = ()     # PSX status tags in the title cell ("REVOKED", "REVISED"), added AFTER posting (Prompt 4b)


@dataclass
class AnnResult:
    items: list[EvidenceItem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)       # things a cache-only run did not find
    failed: dict[str, str] = field(default_factory=dict)   # ticker -> why it failed
    pdfs_downloaded: int = 0
    requests: int = 0                                      # list pages fetched live in this run (cache hits not counted)
    blocked: str | None = None                             # set when PSX refused a request: nothing more was asked


# --- parsing ------------------------------------------------------------------

def parse_announcements_page(html: str, max_skipped_fraction: float = 0.05) -> tuple[list[AnnouncementRow], int, list[str]]:
    """Return (rows, total entries on the server for this query, problems)."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", id="announcementsTable")
    if table is None:
        raise StructureChangedError("announcements table (#announcementsTable) not found")
    headers = [th.get_text(strip=True).upper() for th in table.find_all("th")]
    if headers[:5] != EXPECTED_HEADERS:
        raise StructureChangedError(f"announcements table columns changed: {headers}")
    counter = soup.find(attrs={"data-total": True})
    if counter is None:
        raise StructureChangedError("announcements paging counter (data-total) not found")
    total = int(counter["data-total"])

    rows, problems = [], []
    body = table.find("tbody")
    for tr in (body.find_all("tr") if body else []):
        cells = tr.find_all("td")
        # PSX marks some notices "REVOKED" / "REVISED" with a tag inside the title cell. The tag is added later than the posting, so
        # it is taken OUT of the title (a reader on the posting day could not have seen it) and kept apart in `tags_at_fetch`.
        tags = tuple(t.extract().get_text(" ", strip=True) for t in (cells[4].find_all(class_="tag") if len(cells) > 4 else []))
        text = [" ".join(c.get_text(" ", strip=True).split()) for c in cells]
        try:
            if len(cells) != 6:
                raise ValueError(f"{len(cells)} cells")
            day = datetime.strptime(text[0], "%b %d, %Y").date()
        except ValueError as exc:
            problems.append(f"skipped announcement row ({exc}): {' | '.join(text)[:100]}")
            continue
        link = DOC_LINK.search(str(cells[5]))
        rows.append(AnnouncementRow(day, text[1], text[2].upper(), text[3], text[4], link.group(1) if link else None, tuple(t for t in tags if t)))

    if problems and len(problems) / (len(rows) + len(problems)) > max_skipped_fraction:
        raise StructureChangedError(f"{len(problems)} of {len(rows) + len(problems)} announcement rows unreadable")
    return rows, total, problems


def parse_company_tabs(html: str) -> dict[str, str]:
    """{PSX document id: tab name} from the announcements box of a company page."""
    soup = BeautifulSoup(html, "html.parser")
    box = soup.find(id="announcementsTab")
    if box is None:
        raise StructureChangedError("company page has no announcements box (#announcementsTab)")
    panels = box.find_all("div", class_="tabs__panel")
    if not panels:
        raise StructureChangedError("company page announcements box has no tabs")
    out: dict[str, str] = {}
    for panel in panels:
        name = panel.get("data-name", "")
        for m in DOC_LINK.finditer(str(panel)):
            out.setdefault(m.group(1), name)
    return out


def published_at(day: date, clock: str) -> datetime | None:
    """PSX shows e.g. '9:16 AM' in Pakistan time; None when the time cannot be read."""
    try:
        t = datetime.strptime(clock.strip().upper(), "%I:%M %p").time()
    except ValueError:
        return None
    return datetime.combine(day, t, tzinfo=PKT)


# --- documents (optional, off by default) ---------------------------------------

class PdfCache:
    """data/cache/qual/announcement_pdfs/<document id>.pdf (+ .txt, the extracted text), downloaded once, git-ignored."""

    def __init__(self, root: Path):
        self.root = Path(root) / "announcement_pdfs"

    def path(self, doc_id: str) -> Path:
        if not doc_id.isdigit():
            raise ValueError(f"unexpected document id {doc_id!r}")
        return self.root / f"{doc_id}.pdf"

    def has(self, doc_id: str) -> bool:
        return self.path(doc_id).exists()

    def put(self, doc_id: str, content: bytes) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.path(doc_id)
        path.write_bytes(content)
        return path


MIN_BODY_CHARS = 150


@dataclass(frozen=True)
class DocText:
    status: str            # text | long | needs_ocr | unreadable
    text: str = ""
    pages: int = 0


def describe_document(path: Path, max_pdf_pages: int = 8) -> DocText:
    """Classify a downloaded PDF and return its text (kept local, never stored in an item)."""
    try:
        pages = extract_pages(path)
    except Exception:
        return DocText("unreadable")
    body = " ".join(p for p in pages if p)
    if len(body) < MIN_BODY_CHARS:
        return DocText("needs_ocr", pages=len(pages))
    return DocText("long" if len(pages) > max_pdf_pages else "text", body, len(pages))


# --- rows -> evidence -----------------------------------------------------------

def row_to_item(row: AnnouncementRow, category: str | None, doc_status: str | None = None,
                extra: dict | None = None) -> EvidenceItem:
    ticker = row.symbol
    if row.doc_id:
        item_id = f"{ticker}-ANN-{row.doc_id}"
        url = f"{BASE}/download/document/{row.doc_id}.pdf"
    else:
        digest = hashlib.sha1(f"{row.day}|{row.time}|{row.title}".encode("utf-8")).hexdigest()[:8]
        item_id = f"{ticker}-ANN-{row.day.strftime('%Y%m%d')}-{digest}"
        url = f"{BASE}/company/{ticker}"
    title = row.title.rstrip(". ")
    text = f"{ticker} announcement on {row.day.isoformat()} at {row.time}: {title}."
    if category:
        text += f" PSX lists it under: {category}."
    details: dict = {"title": title, "title_class": classify_title(row.title), "time": row.time, "has_pdf": row.doc_id is not None}
    if row.doc_id:
        details["doc_id"] = row.doc_id
    if is_periodic_report(row.title):
        details["periodic_report"] = True
    if doc_status:
        details["pdf_status"] = doc_status
    if row.tags_at_fetch:     # known only when fetched, not when posted: never in the text, never read by the scoring step
        details["psx_tags_seen_at_fetch_not_at_posting"] = ",".join(row.tags_at_fetch)
    details.update(extra or {})
    return EvidenceItem(id=item_id, ticker=ticker, source=SOURCE, source_url=url, kind="announcement", date=row.day, text=text,
                        credibility=0.95, published_at=published_at(row.day, row.time), category=category, details=details)


# --- the fetcher ----------------------------------------------------------------

class PsxAnnouncements:
    """Company announcements for tickers in [start, end]. One ticker failing does not stop the others;
    a refusal (BlockedError) is re-raised so the collector can stop every PSX source (D7)."""

    name = SOURCE

    def __init__(self, settings: Settings, client: PoliteClient, cache_root: Path, live: bool,
                 session: DpsSession | None = None, page_size: int = 50,
                 pdf_facts: Callable[[AnnouncementRow, str], dict] | None = None, now: datetime | None = None):
        self.now = now
        self.settings, self.client, self.live = settings, client, live
        self.session = session or DpsSession(client)
        self.cache = PageCache(Path(cache_root) / "psx")
        self.pdf_cache = PdfCache(Path(cache_root))
        self.page_size = page_size
        self.pdf_facts = pdf_facts
        self.pdf_text_dir = Path(cache_root) / "announcement_pdfs"

    def collect(self, tickers: Sequence[str], start: date, end: date, by_year: bool = False, categories: bool = True,
                max_pages: int | None = None, stop_after_empty_years: int | None = None) -> AnnResult:
        """`by_year` (Prompt 4b, history): ask PSX one calendar year at a time ([Jan 1, Dec 31], the current year up to `end`) so a
        past year is a closed window whose cached pages never change and are never fetched again; rows are then cut to [start, end].
        `stop_after_empty_years` (backfill only) stops going back for a ticker after that many consecutive empty years.
        `categories=False` skips the company page (its tabs hold only the newest rows, useless for history)."""
        if start > end:
            raise ValueError("start must not be after end")
        res = AnnResult()
        for ticker in dict.fromkeys(t.upper() for t in tickers):
            try:
                if by_year:
                    rows, empty_run = [], 0
                    for year in range(end.year, start.year - 1, -1):
                        lo, hi = date(year, 1, 1), min(date(year, 12, 31), end)
                        try:
                            part = self._list_rows(ticker, lo, hi, res, closed=hi < end and hi == date(year, 12, 31), max_pages=max_pages)
                        except CacheMiss as exc:           # cache-only: this year is not cached; the other years still count
                            res.missing.append(f"announcements {ticker} {year}: {exc}")
                            continue
                        rows += [r for r in part if start <= r.day <= end]
                        empty_run = 0 if part else empty_run + 1
                        if stop_after_empty_years and empty_run >= stop_after_empty_years:
                            res.warnings.append(f"{ticker}: no announcements in {stop_after_empty_years} consecutive years up to {year}; "
                                                f"stopped going back")
                            break
                else:
                    rows = self._list_rows(ticker, start, end, res, max_pages=max_pages)
                categories = self._categories(ticker, res) if categories else {}
                seen: set[str] = set()
                for row in rows:
                    key = row.doc_id or f"{row.day}|{row.time}|{row.title}"
                    if key in seen:
                        continue
                    seen.add(key)
                    status, extra = self._document(row, res)
                    res.items.append(row_to_item(row, categories.get(row.doc_id or ""), status, extra))
            except BlockedError as exc:                    # keep what we have (earlier tickers), ask for nothing more
                res.blocked = str(exc)
                break
            except CacheMiss as exc:
                res.missing.append(f"announcements {ticker}: {exc}")
                continue
            except FetchError as exc:
                res.failed[ticker] = f"{type(exc).__name__}: {exc}"
                continue
            if not rows:
                res.warnings.append(f"{ticker}: no announcements between {start} and {end}")
        return res

    def _list_rows(self, ticker: str, start: date, end: date, res: AnnResult, closed: bool = False,
                   max_pages: int | None = None) -> list[AnnouncementRow]:
        rows: list[AnnouncementRow] = []
        offset = 0
        pages = max_pages or self.settings.qual_max_pages_per_ticker
        for _ in range(pages):
            payload = {"type": "C", "symbol": ticker, "query": "", "count": self.page_size, "offset": offset,
                       "date_from": start.isoformat(), "date_to": end.isoformat(), "page": "annc"}
            namespace = f"announcements/{ticker}_{start}_{end}_{offset}"
            before = self.cache.latest(namespace)
            page, warning = load_cached(namespace, f"POST {BASE}/announcements", self.settings, self.live, self.cache,
                                        fetch=lambda p=payload: self.session.post_form("/announcements", p),
                                        validate=parse_announcements_page, now=self.now,
                                        max_age_hours=float("inf") if closed else None)
            if before is None or page.fetched_utc != before.fetched_utc:
                res.requests += 1
            if warning:
                res.warnings.append(warning)
            parsed, total, problems = parse_announcements_page(page.text)
            res.warnings += problems
            rows += parsed
            offset += self.page_size
            if offset >= total or not parsed:
                break
        else:
            res.warnings.append(f"{ticker}: stopped after {pages} pages ({len(rows)} rows); more exist on PSX")
        kept = []
        for r in rows:
            if r.symbol != ticker:
                res.warnings.append(f"{ticker}: dropped a row for {r.symbol} ({r.title[:40]!r})")
            elif not start <= r.day <= end:
                res.warnings.append(f"{ticker}: dropped a row dated {r.day} outside the requested window")
            else:
                kept.append(r)
        return kept

    def _categories(self, ticker: str, res: AnnResult) -> dict[str, str]:
        """{doc id: PSX tab}. A company page that cannot be read costs the categories only, not the announcements."""
        try:
            page, warning = load_cached(f"company/{ticker}", f"{BASE}/company/{ticker}", self.settings, self.live, self.cache,
                                        fetch=lambda: self.client.get_text(f"{BASE}/company/{ticker}"), validate=parse_company_tabs, now=self.now)
            if warning:
                res.warnings.append(warning)
            return parse_company_tabs(page.text)
        except BlockedError:
            raise
        except FetchError as exc:
            res.warnings.append(f"{ticker}: no categories (company page: {type(exc).__name__}: {exc})")
            return {}

    def _document(self, row: AnnouncementRow, res: AnnResult) -> tuple[str | None, dict]:
        """Only with QUAL_FETCH_PDFS: download (once, capped), read the text locally, keep dated facts only."""
        if not row.doc_id or not self.settings.qual_fetch_pdfs or classify_title(row.title) not in (
                "financial_results", "dividend_or_bonus", "material_information"):
            return None, {}
        if not self.pdf_cache.has(row.doc_id):
            if not self.live or res.pdfs_downloaded >= self.settings.qual_max_pdfs:
                return "not_cached", {}
            try:
                content = self.client.get_bytes(f"{BASE}/download/document/{row.doc_id}.pdf", headers={"Referer": TOKEN_PAGE})
            except BlockedError:
                raise
            except FetchError as exc:
                res.warnings.append(f"document {row.doc_id}: {type(exc).__name__}: {exc}")
                return "download_failed", {}
            if not content.startswith(b"%PDF"):
                res.warnings.append(f"document {row.doc_id}: response was not a PDF ({len(content)} bytes)")
                return "download_failed", {}
            self.pdf_cache.put(row.doc_id, content)
            res.pdfs_downloaded += 1
        doc = describe_document(self.pdf_cache.path(row.doc_id))
        if doc.text:
            (self.pdf_text_dir / f"{row.doc_id}.txt").write_text(doc.text, encoding="utf-8")
        extra = self.pdf_facts(row, doc.text) if (self.pdf_facts and doc.text) else {}
        return doc.status, extra
