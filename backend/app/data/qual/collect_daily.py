"""Daily collection of the allowed live qualitative sources, once, at a low rate (Prompt 4b).

    python -m app.data.qual.collect_daily --live [--days 30] [--gdelt-companies]

What it does, in this order, through one polite client (FETCH_MIN_INTERVAL_S apart, GDELT GDELT_MIN_INTERVAL_S apart, project
User-Agent) and one source guard (a refusal stops that operator's sources for the run; nothing is retried by another route):
  1. PSX announcements for every universe ticker, last --days days, plus each company page (its tabs give PSX's category);
  2. the PSX financial results table (one page);
  3. the Dawn business RSS feed (one request);
  4. GDELT tone and article counts for the three market phrases (six requests); --gdelt-companies adds two per ticker.
Every response is appended to data/cache/qual (nothing is overwritten); news and GDELT history therefore builds up one run at a time,
and app.signals.build reads every cached copy. A dated log goes to data/cache/logs/collect-<YYYY-MM-DD>[-HHMMSS].json.
Without --live (and LIVE_FETCH=false) nothing is fetched: the run reads the cache and says so. It schedules nothing itself
(docs/data-sources.md, "Daily collection", has the Windows Task Scheduler steps). About 60 requests, roughly 6 minutes.
Sources switched off in the registry or by QUAL_DISABLED_SOURCES are never called.
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core.config import Settings, get_settings
from app.data.fetch.client import PoliteClient
from app.data.qual.collect import collect_qual
from app.data.qual.registry import SourceGuard
from app.data.tickers import load_universe
from app.schemas import PKT


def run_daily(settings: Settings, live: bool, days: int = 30, gdelt_companies: bool = False, client=None, now: datetime | None = None,
              log_dir: Path | None = None, tickers: list[str] | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    end = now.astimezone(PKT).date()
    start = end - timedelta(days=days)
    universe = load_universe()
    tickers = tickers or universe.tickers()
    client = client or PoliteClient(settings, live=live)
    guard = SourceGuard(settings)
    a = collect_qual(settings, tickers, start, end, live=live, universe=universe, client=client, guard=guard, now=now,
                     only={"psx_announcements", "psx_results", "dawn_business"})
    b = collect_qual(settings, tickers if gdelt_companies else [], start, end, live=live, universe=universe, client=client, guard=guard,
                     now=now, only={"gdelt_tone"})
    sources = {**{k: v for k, v in a.sources.items() if k != "gdelt_tone"}, **{k: v for k, v in b.sources.items() if k == "gdelt_tone"}}
    log = {"run_utc": now.isoformat(), "live": live, "window": [start.isoformat(), end.isoformat()], "tickers": tickers,
           "gdelt_companies": gdelt_companies,
           "sources": {k: {"status": v.status, "items": v.items, "by_kind": v.by_kind, "message": v.message[:300]} for k, v in sorted(sources.items())},
           "blocked": a.blocked + b.blocked, "missing": (a.missing + b.missing)[:50], "warnings": (a.warnings + b.warnings)[:100]}
    log_dir = Path(log_dir or settings.data_dir / "cache" / "logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"collect-{end.isoformat()}.json"
    if path.exists():
        path = log_dir / f"collect-{end.isoformat()}-{now.strftime('%H%M%S')}.json"
    path.write_text(json.dumps(log, indent=2, default=str), encoding="utf-8")
    log["log_path"] = str(path)
    return log


def main(argv=None, settings: Settings | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--live", action="store_true", help="allow network requests (default: LIVE_FETCH from backend/.env, false)")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--gdelt-companies", action="store_true", help="also ask GDELT about each company (2 requests per ticker)")
    a = p.parse_args(argv)
    settings = settings or get_settings()
    live = a.live or settings.live_fetch
    log = run_daily(settings, live, a.days, a.gdelt_companies)
    print(f"live={live}, window {log['window'][0]} to {log['window'][1]}")
    for k, v in log["sources"].items():
        print(f"  {k:20s} {v['status']:10s} {v['items']:5d} items {v['message'][:120]}")
    if not live:
        print("nothing was fetched (cache only): pass --live to collect")
    print(f"log: {log['log_path']}")
    return 2 if log["blocked"] else 0


if __name__ == "__main__":
    sys.exit(main())
