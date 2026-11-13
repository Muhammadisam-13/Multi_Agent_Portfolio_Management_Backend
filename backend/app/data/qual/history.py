"""Qualitative history from EVERY cached copy, never the network (Prompt 4b).

The page cache is keyed by the window a run asked for (a backfill asks one calendar year, a daily run the last 30 days, GDELT its
own span), so a later run never finds an earlier run's pages under its own key. History is therefore the union of all cached
copies of each source, merged by the source's own stable keys:
  - announcements: the PSX document id (or day + time + title when a row has no PDF); category = the tab of any cached company page;
  - results table: the whole row (a row seen in several copies is one row; the copied repeated-posting rule then applies);
  - news: every cached feed copy merged by link (what NewsCollector already does);
  - GDELT: per query and UTC day, the EARLIEST copy in which that day was already complete (point-in-time: a later re-fetch that
    may include late-indexed articles never replaces what was known first).
Each item records `details["fetched_utc"]`, the first fetch that held it. Then ticker isolation and de-duplication as in collect_qual.
"""

import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from app.core.config import Settings
from app.data.fetch.cache import PageCache
from app.data.fetch.errors import StructureChangedError
from app.data.qual.aliases import AliasMatcher, _phrase
from app.data.qual.collect import FEEDS, QualResult, SourceReport, _dedupe, note_unused_sources
from app.data.qual.gdelt import MACRO_QUERIES, GdeltTone, ToneQuery, daily, parse_timeline, queries_for
from app.data.qual.news_rss import NewsCollector
from app.data.qual.psx_announcements import AnnouncementRow, parse_announcements_page, parse_company_tabs
from app.data.qual.psx_announcements import row_to_item as ann_item
from app.data.qual.psx_results import drop_repeated_postings, name_map, parse_results_page
from app.data.qual.psx_results import row_to_item as result_item
from app.data.qual.registry import SourceDisallowed, SourceGuard
from app.data.quant.calendar import TradingCalendar
from app.data.tickers import Universe
from app.schemas import MACRO, EvidenceItem

_GDELT_NS = re.compile(r"^(?P<ticker>[A-Z0-9]+)_(?P<key>[A-Z0-9]+)_(?P<mode>timelinetone|timelinevolraw)_(?P<span>\d{4}-\d\d-\d\d_\d{4}-\d\d-\d\d)$")


def _with_fetched(item: EvidenceItem, fetched: datetime) -> EvidenceItem:
    return item.model_copy(update={"details": {**(item.details or {}), "fetched_utc": fetched.isoformat()}})


def announcements_from_cache(cache: PageCache, ticker: str, start: date, end: date, warnings: list[str]) -> list[EvidenceItem]:
    rows: dict[str, tuple[AnnouncementRow, datetime]] = {}
    for page in cache.copies(f"announcements/{ticker}_*"):
        try:
            parsed, _, problems = parse_announcements_page(page.text)
        except StructureChangedError as exc:
            warnings.append(f"announcements {ticker}: cached copy {page.path.name} unreadable ({exc})")
            continue
        for r in parsed:
            if r.symbol == ticker and start <= r.day <= end:
                rows.setdefault(r.doc_id or f"{r.day}|{r.time}|{r.title}", (r, page.fetched_utc))
    tabs: dict[str, str] = {}
    for page in cache.copies(f"company/{ticker}"):
        try:
            for doc, tab in parse_company_tabs(page.text).items():
                tabs.setdefault(doc, tab)
        except StructureChangedError:
            continue
    return [_with_fetched(ann_item(r, tabs.get(r.doc_id or "")), f) for r, f in sorted(rows.values(), key=lambda t: (t[0].day, t[0].time, t[0].title))]


def results_from_cache(cache: PageCache, universe: Universe, tickers: set[str], start: date, end: date, calendar: TradingCalendar,
                       warnings: list[str]) -> tuple[list[EvidenceItem], Counter]:
    seen: dict[tuple, tuple[object, datetime]] = {}
    for page in cache.copies("financial_announcements"):
        try:
            parsed, _ = parse_results_page(page.text)
        except StructureChangedError as exc:
            warnings.append(f"results table: cached copy {page.path.name} unreadable ({exc})")
            continue
        for r in parsed:
            seen.setdefault(tuple(vars(r).values()), (r, page.fetched_utc))
    first_fetch = {id(r): f for r, f in seen.values()}
    rows, _ = drop_repeated_postings([r for r, _ in seen.values()])
    names = name_map(universe)
    out, unmatched = [], Counter()
    for r in rows:
        if not start <= r.day <= end:
            continue
        t = names.get(_phrase(r.company))
        if t is None:
            unmatched[r.company] += 1
        elif t in tickers:
            out.append(_with_fetched(result_item(r, t, calendar), first_fetch[id(r)]))
    return out, unmatched


def tone_from_cache(cache: PageCache, settings: Settings, universe: Universe, tickers: list[str], start: date, end: date,
                    calendar: TradingCalendar, missing: list[str] | None = None) -> list[EvidenceItem]:
    groups: dict[tuple[str, str, str], dict[str, list]] = {}
    for folder in sorted(p for p in cache.root.glob("*") if p.is_dir()):
        m = _GDELT_NS.match(folder.name)
        if m:
            groups.setdefault((m["ticker"], m["key"], m["span"]), {}).setdefault(m["mode"], []).extend(cache.copies(folder.name))
    wanted = {q.ticker + ":" + q.key: q for q in queries_for(universe, tickers)}
    maker = GdeltTone(settings, None, cache.root.parent, False, universe, calendar)
    best: dict[tuple[str, date], tuple[datetime, EvidenceItem]] = {}
    for (ticker, key, _), modes in groups.items():
        q = wanted.get(f"{ticker}:{key}") or (ToneQuery(MACRO, key, MACRO_QUERIES[key]) if ticker == MACRO and key in MACRO_QUERIES else None)
        if q is None or ticker not in set(tickers) | {MACRO}:
            continue
        for tone_page in modes.get("timelinetone", []):
            vol = [p for p in modes.get("timelinevolraw", []) if abs(p.fetched_utc - tone_page.fetched_utc) <= timedelta(minutes=15)]
            if not vol:
                continue
            fetched = min(tone_page.fetched_utc, vol[0].fetched_utc)
            try:
                days = daily(parse_timeline(tone_page.text), parse_timeline(vol[0].text))
            except StructureChangedError:
                continue
            for d, (tone, n) in days.items():
                if d >= fetched.date():                       # unfinished UTC day at that fetch
                    continue
                visible = calendar.next_trading_day_after(d)
                if not start <= visible <= end:
                    continue
                k = (f"{ticker}:{key}", d)
                if k not in best or fetched < best[k][0]:
                    best[k] = (fetched, _with_fetched(maker._item(q, d, visible, tone, n), fetched))
    if missing is not None:                      # queries no cached copy answers (a refused or never-run fetch): the caller decides how loud to be
        have = {f"{ticker}:{key}" for (ticker, key, _) in groups}
        wanted_all = set(wanted) | {f"{MACRO}:{k}" for k in MACRO_QUERIES}
        missing += [f"gdelt {tag}: no cached copy" for tag in sorted(wanted_all - have)]
    return [v for _, v in sorted(best.values(), key=lambda t: t[1].id)]


def collect_history(settings: Settings, tickers: list[str], start: date, end: date, universe: Universe, calendar: TradingCalendar,
                    cache_root: Path | None = None, guard: SourceGuard | None = None, now: datetime | None = None) -> QualResult:
    """Every cached qualitative item for [start, end] and these tickers (+ MACRO). Never fetches. Switched-off sources are left out."""
    cache_root = Path(cache_root or settings.data_dir / "cache" / "qual")
    guard = guard or SourceGuard(settings)
    tickers = [t.upper() for t in tickers]
    res = QualResult()

    def allowed(sid: str) -> bool:
        try:
            guard.check(sid)
            return True
        except SourceDisallowed as exc:
            res.sources[sid] = SourceReport(sid, "skipped", str(exc))
            return False

    psx = PageCache(cache_root / "psx")
    if allowed("psx_announcements"):
        for t in tickers:
            res.items += announcements_from_cache(psx, t, start, end, res.warnings)
        res.sources["psx_announcements"] = SourceReport("psx_announcements", "ok", "from every cached copy")
    if allowed("psx_results"):
        items, unmatched = results_from_cache(psx, universe, set(tickers), start, end, calendar, res.warnings)
        res.items += items
        res.unmatched_companies = dict(unmatched)
        res.sources["psx_results"] = SourceReport("psx_results", "ok", "from every cached copy")
    matcher = AliasMatcher(universe)
    for feed in FEEDS:
        if allowed(feed.source_id):
            r = NewsCollector(settings, None, cache_root, False, matcher, now=now).collect(feed, guard.sources[feed.source_id], start, end)
            res.items += r.items
            res.warnings += r.warnings
            res.missing += r.missing
            res.sources[feed.source_id] = SourceReport(feed.source_id, "ok" if r.items else "not cached", r.status[feed.source_id].message)
    if allowed("gdelt_tone"):
        gaps: list[str] = []
        res.items += tone_from_cache(PageCache(cache_root / "gdelt", suffix=".json"), settings, universe, tickers, start, end, calendar, gaps)
        res.missing += gaps
        res.sources["gdelt_tone"] = SourceReport("gdelt_tone", "ok" if not gaps else "partial",
                                                 "earliest complete copy per day" + (f"; {len(gaps)} queries have no cached copy" if gaps else ""))
    note_unused_sources(res, guard, None, FEEDS)
    keep = set(tickers) | {MACRO}
    res.items = [i for i in res.items if i.ticker in keep]
    _dedupe(res)
    for sid, rep in res.sources.items():
        mine = [i for i in res.items if i.source == sid]
        rep.items, rep.by_kind = len(mine), dict(sorted(Counter(i.kind for i in mine).items()))
    return res
