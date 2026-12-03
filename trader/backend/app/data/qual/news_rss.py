"""RSS news -> EvidenceItems of kind "news" (D29).

Stored per entry: headline, link, date, source name and at most `snippet_chars` characters of the feed's own description
(0 = none); never an article. Each fetched feed is cached whole under data/cache/qual/news/<source>/ and never overwritten.
A feed only lists its newest entries, so history builds up over runs: the collector reads EVERY cached copy of a feed,
merges them by link and builds the items from the merged set. A cache-only rebuild therefore gives the same items.

The date of an item is the Pakistan-time day of its pubDate (an entry without a readable pubDate cannot be dated and is
dropped, with a warning). An entry dated later than the moment its feed copy was fetched is dropped too (a feed error that
would look like the future). A feed whose newest entry is older than `stale_days` when fetched is reported STALE and dropped.
Items are linked to tickers by app.data.qual.aliases (title + stored snippet only, so every match can be audited from the item);
nothing matched, or a market wrap naming too many companies, gives ticker MACRO.
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from app.core.config import Settings
from app.data.fetch.cache import PageCache, load_cached
from app.data.fetch.client import PoliteClient
from app.data.fetch.errors import CacheMiss, StructureChangedError
from app.data.qual.aliases import AliasMatcher
from app.data.qual.registry import QualSource
from app.schemas import MACRO, PKT, EvidenceItem

STALE_DAYS = 14


@dataclass(frozen=True)
class FeedEntry:
    title: str
    link: str
    guid: str
    published: datetime | None
    description: str          # plain text, whitespace collapsed, not yet truncated


@dataclass(frozen=True)
class Feed:
    source_id: str            # registry id, also the `source` of its items
    url: str


@dataclass
class FeedStatus:
    source_id: str
    url: str
    ok: bool = False
    message: str = ""
    entries: int = 0
    newest: datetime | None = None
    copies: int = 0


@dataclass
class NewsOut:
    items: list[EvidenceItem] = field(default_factory=list)
    status: dict[str, FeedStatus] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


# --- parsing ------------------------------------------------------------------

def _plain(html: str) -> str:
    return " ".join(BeautifulSoup(html or "", "html.parser").get_text(" ", strip=True).split())


def parse_rss(xml_text: str) -> list[FeedEntry]:
    """Entries of an RSS 2.0 feed. Raises StructureChangedError for anything that is not one (or that declares entities)."""
    head = xml_text[:4000].lower()
    if "<!doctype" in head or "<!entity" in head:
        raise StructureChangedError("feed declares a DOCTYPE or entities: refused (not parsed)")
    try:
        root = ET.fromstring(xml_text.lstrip("﻿").encode("utf-8"))
    except ET.ParseError as exc:
        raise StructureChangedError(f"feed is not valid XML: {exc}") from exc
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise StructureChangedError(f"not an RSS 2.0 feed (root element {root.tag!r})")
    entries = []
    for it in channel.findall("item"):
        title = _plain(it.findtext("title") or "")
        link = (it.findtext("link") or "").strip()
        if not title or not link:
            continue
        pub = None
        raw = (it.findtext("pubDate") or "").strip()
        if raw:
            try:
                pub = parsedate_to_datetime(raw)
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pub = None
        entries.append(FeedEntry(title, link, (it.findtext("guid") or link).strip(), pub, _plain(it.findtext("description") or "")))
    return entries


def snippet(description: str, limit: int) -> str:
    """At most `limit` characters (ellipsis included), cut at a word boundary. '' when limit is 0."""
    if limit <= 0 or not description:
        return ""
    if len(description) <= limit:
        return description
    cut = description[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (cut or description[:limit - 1]) + "…"


def pkt_day(dt: datetime) -> date:
    return dt.astimezone(PKT).date()


def _validate(text: str) -> None:
    parse_rss(text)


# --- the collector --------------------------------------------------------------

class NewsCollector:
    def __init__(self, settings: Settings, client: PoliteClient, cache_root: Path, live: bool, matcher: AliasMatcher,
                 stale_days: int = STALE_DAYS, now: datetime | None = None):
        self.now = now
        self.settings, self.client, self.live, self.matcher, self.stale_days = settings, client, live, matcher, stale_days
        self.cache_root = Path(cache_root) / "news"

    def collect(self, feed: Feed, src: QualSource, start: date, end: date) -> NewsOut:
        out = NewsOut()
        st = out.status[feed.source_id] = FeedStatus(feed.source_id, feed.url)
        cache = PageCache(self.cache_root / feed.source_id, suffix=".xml")
        try:
            load_cached("feed", feed.url, self.settings, self.live, cache,
                        fetch=lambda: self.client.get_text(feed.url), validate=_validate, now=self.now)
        except CacheMiss as exc:
            out.missing.append(f"{feed.source_id}: {exc}")
            st.message = str(exc)
            return out
        entries: dict[str, tuple[FeedEntry, datetime]] = {}             # link -> (entry, fetched_utc of the copy it came from)
        folder = self.cache_root / feed.source_id / "feed"
        for path in sorted(p for p in folder.glob("*.xml")):
            meta = path.with_name(path.stem + ".meta.json")
            fetched = datetime.fromisoformat(json.loads(meta.read_text(encoding="utf-8"))["fetched_utc"])
            try:
                copy = parse_rss(path.read_text(encoding="utf-8"))
            except StructureChangedError as exc:
                out.warnings.append(f"{feed.source_id}: cached copy {path.name} unreadable ({exc})")
                continue
            st.copies += 1
            for e in copy:
                entries.setdefault(e.link, (e, fetched))
        st.entries = len(entries)
        dated = [e.published for e, f in entries.values() if e.published and e.published <= f + timedelta(hours=1)]    # a future date is a feed error, not freshness
        st.newest = max(dated) if dated else None
        newest_fetch = max((f for _, f in entries.values()), default=None)
        if st.newest is None or (newest_fetch and newest_fetch - st.newest > timedelta(days=self.stale_days)):
            st.message = f"STALE: newest entry {st.newest.isoformat() if st.newest else 'unknown'}; feed dropped"
            return out
        st.ok = True
        undated = 0
        for e, fetched in sorted(entries.values(), key=lambda t: (t[0].published or fetched, t[0].link)):
            if e.published is None:
                undated += 1
                continue
            if e.published > fetched + timedelta(hours=1):
                out.warnings.append(f"{feed.source_id}: dropped an entry dated after its feed was fetched ({e.link})")
                continue
            day = pkt_day(e.published)
            if not start <= day <= end:
                continue
            out.items += self._items(e, day, feed, src, fetched)
        if undated:
            out.warnings.append(f"{feed.source_id}: {undated} entries without a readable pubDate were dropped (cannot be dated)")
        return out

    def _items(self, e: FeedEntry, day: date, feed: Feed, src: QualSource, fetched: datetime | None = None) -> list[EvidenceItem]:
        snip = snippet(e.description, src.snippet_chars)
        body = f"{e.title}" + (f" - {snip}" if snip else "")
        digest = hashlib.sha1(e.guid.encode("utf-8")).hexdigest()[:10]
        matches = self.matcher.tickers_for(f"{e.title} {snip}")
        text = f"News ({src.name}, {day.isoformat()}): {body}" + (f" [{src.attribution}]" if src.attribution else "")
        common = dict(source=feed.source_id, source_url=e.link, kind="news", date=day, text=text, credibility=src.credibility,
                      published_at=e.published.astimezone(PKT))
        base_details = {"title": e.title, "feed": feed.url}
        if fetched is not None:                      # first cached copy that held the entry (Prompt 4b: cards show the fetch date)
            base_details["fetched_utc"] = fetched.isoformat()
        if not matches:
            return [EvidenceItem(id=f"{MACRO}-NEWS-{digest}", ticker=MACRO, details=base_details, **common)]
        return [EvidenceItem(id=f"{m.ticker}-NEWS-{digest}", ticker=m.ticker, matched_alias=m.alias, details=base_details, **common)
                for m in matches]
