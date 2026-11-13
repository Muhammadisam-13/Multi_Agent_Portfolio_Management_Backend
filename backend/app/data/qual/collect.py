"""Collect every qualitative source for a window (D29): announcements, results, news, global tone.

    python -m app.data.qual.collect --tickers OGDC,HBL --days 30 [--live]

Rules the collector enforces:
  - a source the registry marks disallowed (or QUAL_DISABLED_SOURCES switches off) is never called;
  - every source runs on its own: a failure, a stale feed or a refusal is recorded and the others continue;
  - a refusal (HTTP 401/403/429) by one source stops every source of the same operator for this run, nothing is retried or worked around;
  - nothing is fetched unless `live` is true (then only what the cache does not have fresh); otherwise only data/cache/qual is read.
"""

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from app.core.config import Settings, get_settings
from app.data.fetch.client import PoliteClient
from app.data.fetch.dps_session import DpsSession
from app.data.fetch.errors import BlockedError, FetchError
from app.data.qual.aliases import AliasMatcher
from app.data.qual.dedupe import dedupe
from app.data.qual.gdelt import GdeltTone
from app.data.qual.news_rss import Feed, NewsCollector
from app.data.qual.psx_announcements import PsxAnnouncements
from app.data.qual.psx_results import PsxResults
from app.data.qual.registry import SOURCES, SourceDisallowed, SourceGuard
from app.data.quant.calendar import TradingCalendar
from app.data.tickers import Universe, load_universe
from app.schemas import MACRO, EvidenceItem

FEEDS = [Feed("dawn_business", "https://www.dawn.com/feeds/business")]


@dataclass
class SourceReport:
    source: str
    status: str                  # ok | skipped | refused | failed | not cached | stale
    message: str = ""
    items: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)


@dataclass
class QualResult:
    items: list[EvidenceItem] = field(default_factory=list)
    sources: dict[str, SourceReport] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    dedupe: dict[str, dict] = field(default_factory=dict)
    blocked: list[str] = field(default_factory=list)
    unmatched_companies: dict[str, int] = field(default_factory=dict)

    def counts(self) -> dict[str, dict[str, int]]:
        c: dict[str, Counter] = {}
        for i in self.items:
            c.setdefault(i.source, Counter())[i.kind] += 1
        return {s: dict(sorted(k.items())) for s, k in sorted(c.items())}

    def manifest(self) -> dict:
        """Everything a reader needs to know about this collection; no item text."""
        return {
            "sources": {k: {"status": v.status, "message": v.message, "items": v.items, "by_kind": v.by_kind}
                        for k, v in sorted(self.sources.items())},
            "dedupe": self.dedupe, "blocked": self.blocked, "warnings": self.warnings,
            "unmatched_company_names": dict(sorted(self.unmatched_companies.items())),
        }


def calendar_from_cache(settings: Settings, universe: Universe) -> TradingCalendar:
    """Trading days from the cached stock price histories (the same union the snapshot builder uses)."""
    days: set[date] = set()
    folder = settings.data_dir / "cache" / "prices" / settings.price_source
    for t in universe.tickers():
        f = folder / f"{t}.csv"
        if f.exists():
            days.update(pd.to_datetime(pd.read_csv(f, usecols=["date"])["date"]).dt.date)
    return TradingCalendar(days)


def collect_qual(settings: Settings, tickers: list[str], start: date, end: date, live: bool, universe: Universe | None = None,
                 calendar: TradingCalendar | None = None, client: PoliteClient | None = None, guard: SourceGuard | None = None,
                 cache_root: Path | None = None, feeds: list[Feed] | None = None, now: datetime | None = None,
                 only: set[str] | None = None) -> QualResult:
    universe = universe or load_universe()
    calendar = calendar or calendar_from_cache(settings, universe)
    client = client or PoliteClient(settings, live=live)
    guard = guard or SourceGuard(settings)
    cache_root = cache_root or settings.data_dir / "cache" / "qual"
    feeds = FEEDS if feeds is None else feeds
    tickers = [t.upper() for t in tickers]
    matcher = AliasMatcher(universe)
    res = QualResult()
    session = DpsSession(client)

    def run(source_id: str, job):
        """Run one source behind the guard; whatever happens, the report says what and the others carry on."""
        if only is not None and source_id not in only:
            return
        try:
            guard.check(source_id)
        except SourceDisallowed as exc:
            res.sources[source_id] = SourceReport(source_id, "skipped", str(exc))
            return
        try:
            items, missing, warnings, message, *rest = job()
        except BlockedError as exc:
            guard.block_group(source_id, str(exc)[:120])
            res.sources[source_id] = SourceReport(source_id, "refused", str(exc))
            res.blocked.append(f"{source_id}: {exc}")
            return
        except Exception as exc:     # noqa: BLE001 - one source failing must not stop the others
            res.sources[source_id] = SourceReport(source_id, "failed", f"{type(exc).__name__}: {exc}")
            return
        res.warnings += warnings
        res.missing += missing
        res.items += items
        refused = rest[0] if rest else None             # a refusal after some items were collected: keep them, stop the operator
        if refused:
            guard.block_group(source_id, refused[:120])
            res.blocked.append(f"{source_id}: {refused}")
        status = "refused" if refused else "not cached" if missing and not items else "ok"
        res.sources[source_id] = SourceReport(source_id, status, message, len(items), dict(sorted(Counter(i.kind for i in items).items())))

    def ann_job():
        a = PsxAnnouncements(settings, client, cache_root, live, session=session, now=now)
        r = a.collect(tickers, start, end)
        msg = "; ".join(f"{t}: {why}" for t, why in r.failed.items())
        return r.items, r.missing, r.warnings, msg, r.blocked

    def results_job():
        r = PsxResults(settings, client, cache_root, live, universe, calendar, now=now).collect(tickers, start, end)
        res.unmatched_companies = dict(r.unmatched)
        return r.items, r.missing, r.warnings, f"{sum(r.unmatched.values())} rows for companies outside the universe"

    run("psx_announcements", ann_job)
    run("psx_results", results_job)

    for feed in feeds:
        def news_job(feed=feed):
            src = guard.sources[feed.source_id]
            r = NewsCollector(settings, client, cache_root, live, matcher, now=now).collect(feed, src, start, end)
            st = r.status[feed.source_id]
            if not st.ok and not r.missing:
                raise RuntimeError(st.message or "feed unusable")
            return r.items, r.missing, r.warnings, f"{st.entries} entries in {st.copies} cached copies, newest {st.newest}"
        run(feed.source_id, news_job)

    def gdelt_job():
        r = GdeltTone(settings, client, cache_root, live, universe, calendar, now=now).collect(tickers, start, end)
        bad = {k: v for k, v in r.status.items() if not v.startswith("ok")}
        return r.items, r.missing, r.warnings, "; ".join(f"{k} {v}" for k, v in bad.items()) or f"{len(r.status)} queries ok", r.blocked
    run("gdelt_tone", gdelt_job)

    note_unused_sources(res, guard, only, feeds)

    allowed = set(tickers) | {MACRO}                 # ticker isolation: a story about a company outside this run is dropped, not made MACRO
    res.items = [i for i in res.items if i.ticker in allowed]
    _dedupe(res)
    for sid, rep in res.sources.items():             # the report counts what is kept: after ticker isolation and merging
        mine = [i for i in res.items if i.source == sid]
        rep.items, rep.by_kind = len(mine), dict(sorted(Counter(i.kind for i in mine).items()))
    return res


def note_unused_sources(res: QualResult, guard: SourceGuard, only: set[str] | None, feeds: list[Feed]) -> None:
    """Sources never called, so the manifest says why (the reason of the registry, or "no loader in this build")."""
    for sid, src in SOURCES.items():
        if sid not in res.sources and (only is None or sid in only) and sid not in {"psx_company_page"} and sid not in {f.source_id for f in feeds}:
            try:
                guard.check(sid)
                res.sources[sid] = SourceReport(sid, "skipped", "no loader in this build")
            except SourceDisallowed as exc:
                res.sources[sid] = SourceReport(sid, "skipped", str(exc))


def _dedupe(res: QualResult) -> None:
    """News: one event for the same story (token overlap). Announcements: repeated postings of the same title."""
    news = [i for i in res.items if i.kind == "news"]
    anns = [i for i in res.items if i.kind == "announcement"]
    rest = [i for i in res.items if i.kind not in ("news", "announcement")]
    news2, rn = dedupe(news, threshold=0.6, window_days=3)
    anns2, ra = dedupe(anns, threshold=1.0, window_days=1)       # a repeat is the same title on the same or the next day
    res.items = rest + news2 + anns2
    res.dedupe = {"news": {"before": len(news), "after": len(news2), "clusters": rn.clusters, "dropped": rn.dropped},
                  "announcements": {"before": len(anns), "after": len(anns2), "clusters": ra.clusters, "dropped": ra.dropped}}
    for name, rep in (("news", rn), ("announcements", ra)):
        if rep.merged:
            res.warnings.append(f"{name}: {rep.merged} repeated reports merged into {rep.clusters} events (ids in the manifest)")


def main(argv=None, settings: Settings | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--tickers", required=True, help="comma-separated symbols")
    p.add_argument("--start", type=date.fromisoformat)
    p.add_argument("--end", type=date.fromisoformat)
    p.add_argument("--days", type=int, default=30, help="window length ending at --end (default today, Pakistan time)")
    p.add_argument("--live", action="store_true", help="allow network requests (default: cache only)")
    p.add_argument("--only", help="comma-separated source ids to run (default: all)")
    p.add_argument("--report", type=Path, help="write the manifest and three example items to this JSON file")
    a = p.parse_args(argv)
    settings = settings or get_settings()
    end = a.end or (datetime.now(timezone.utc) + timedelta(hours=5)).date()
    start = a.start or end - timedelta(days=a.days)
    res = collect_qual(settings, a.tickers.split(","), start, end, live=a.live, only=set(a.only.split(",")) if a.only else None)
    print(f"window {start} to {end}, live={a.live}")
    for k, v in res.sources.items():
        print(f"  {k:20s} {v.status:10s} {v.items:5d} items {v.by_kind} {v.message[:160]}")
    print("counts per source and kind:", json.dumps(res.counts()))
    for i in sorted(res.items, key=lambda i: (i.source, i.date))[:3]:
        print(f"  example [{i.kind}] {i.id} {i.date}: {i.text[:200]}")
    if a.report:
        a.report.write_text(json.dumps({"window": [str(start), str(end)], **res.manifest(), "counts": res.counts()}, indent=2, default=str),
                            encoding="utf-8")
    return 2 if res.blocked else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FetchError as exc:
        print(f"stopped ({type(exc).__name__}): {exc}", file=sys.stderr)
        sys.exit(1)
