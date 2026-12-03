"""Backfill PSX company announcements as far back as PSX shows them, for the event study (Prompt 4b).

    python -m app.data.qual.backfill --tickers-file app/data/universe.json --from-year 2012 [--live]

One calendar year at a time per ticker (closed past years are cached once and never fetched again), 50 rows per page, the
polite client's spacing (FETCH_MIN_INTERVAL_S, 5 s), the project User-Agent, the page's own token. Going back stops for a
ticker after two consecutive empty years. Any refusal (HTTP 401/403/429) stops the whole run at once; nothing is retried by
another route. Resumable: a second run reads what is cached and asks only for what is missing. Without --live nothing is fetched.

The financial results table (psx_results) is NOT backfilled: it is one static page holding about six months, with no archive
link (checked 2026-11-12), so EPS history before that is not available from PSX's table.

PSX's published Terms of Use forbid robots and database building without written permission; permission was received on 2026-11-12
(as relayed, docs/permissions.md, D32). Switch it off with QUAL_DISABLED_SOURCES=psx_announcements.
"""

import argparse
import json
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from app.core.config import Settings, get_settings
from app.data.fetch.client import PoliteClient
from app.data.fetch.dps_session import DpsSession
from app.data.qual.psx_announcements import PsxAnnouncements
from app.data.qual.registry import SourceDisallowed, SourceGuard
from app.data.tickers import read_tickers_file
from app.schemas import PKT

MAX_PAGES_PER_YEAR = 20          # 1,000 rows a year; the busiest ticker seen (OGDC) has about 65


def backfill(settings: Settings, tickers: list[str], from_year: int, end: date, live: bool, client=None, cache_root: Path | None = None,
             now: datetime | None = None, log=print) -> dict:
    SourceGuard(settings).check("psx_announcements")         # raises SourceDisallowed before any request
    client = client or PoliteClient(settings, live=live)
    cache_root = cache_root or settings.data_dir / "cache" / "qual"
    ann = PsxAnnouncements(settings, client, cache_root, live, session=DpsSession(client), now=now)
    report: dict = {"run_utc": (now or datetime.now(timezone.utc)).isoformat(), "live": live, "from_year": from_year,
                    "end": end.isoformat(), "tickers": {}, "requests": 0, "blocked": None, "missing": [], "warnings": []}
    for t in tickers:
        r = ann.collect([t], date(from_year, 1, 1), end, by_year=True, categories=False, max_pages=MAX_PAGES_PER_YEAR,
                        stop_after_empty_years=2)
        report["requests"] += r.requests
        report["missing"] += r.missing
        report["warnings"] += [w for w in r.warnings if "stopped going back" in w or "more exist" in w]
        years = Counter(i.date.year for i in r.items)
        report["tickers"][t] = {"items": len(r.items), "oldest": min((i.date for i in r.items), default=None),
                                "by_year": dict(sorted(years.items())), "failed": r.failed.get(t)}
        log(f"{t}: {len(r.items)} announcements, oldest {report['tickers'][t]['oldest']}, {r.requests} requests this run"
            + (f", failed: {r.failed[t]}" if t in r.failed else ""))
        if r.blocked:
            report["blocked"] = f"{t}: {r.blocked}"
            log(f"STOPPED: PSX refused a request ({r.blocked}); nothing else was asked")
            break
    return report


def main(argv=None, settings: Settings | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--tickers-file", type=Path, required=True)
    p.add_argument("--from-year", type=int, default=2012)
    p.add_argument("--end", type=date.fromisoformat, default=None, help="last day (default: today in Pakistan)")
    p.add_argument("--live", action="store_true", help="allow network requests (default: cache only)")
    p.add_argument("--report", type=Path, default=None, help="JSON report path (default data/cache/qual/backfill-<date>.json)")
    a = p.parse_args(argv)
    settings = settings or get_settings()
    end = a.end or datetime.now(timezone.utc).astimezone(PKT).date()
    try:
        rep = backfill(settings, read_tickers_file(a.tickers_file), a.from_year, end, a.live)
    except SourceDisallowed as exc:
        print(f"not run: {exc}", file=sys.stderr)
        return 1
    out = a.report or settings.data_dir / "cache" / "qual" / f"backfill-{end.isoformat()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    print(f"{rep['requests']} live requests; report {out}")
    return 2 if rep["blocked"] else 0


if __name__ == "__main__":
    sys.exit(main())
