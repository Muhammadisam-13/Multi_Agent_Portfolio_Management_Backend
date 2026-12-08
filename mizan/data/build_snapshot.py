"""Build a frozen evidence snapshot from PSX financial results and (optionally) psxdata prices.

All sources run from the local cache (data/cache/) unless --live is given. With --live,
missing data is fetched once and cached; cached prices are re-fetched only with --refresh-prices.
--announcements adds PSX company announcements and their PDF text (decision D7) for --start..--end;
--reports also adds narrative chunks from the long reports (annual/quarterly) and investor presentations found among them.
Prices come from the local psxdata price cache by default. --prices-from database reads them from evidence.prices instead (the central
database, kept current by scripts/update_prices.py), with the read-only MIZAN_DATABASE_URL (environment, else the root .env); the local cache
is then neither read nor written. A ticker whose stored prices end more than STALE_DAYS before --end stops the build.
--names-file maps company names on the results page to tickers (default data/ticker_names.json). --all-results-pages merges every cached copy
of the results page (the page shows only recent months; the newest copy wins where a filing differs) and drops results after --end.
--cached-pdfs-only reads announcement PDFs that are already cached and downloads no others (those announcements keep their title only).

Examples:
    python -m mizan.data.build_snapshot --name demo-v1 --tickers OGDC HUBC HBL --no-prices
    python -m mizan.data.build_snapshot --name demo-v2 --tickers OGDC HUBC HBL         --start 2026-04-13 --end 2026-10-12 --announcements --reports
    python -m mizan.data.build_snapshot --name demo-v1 --tickers OGDC HUBC HBL \
        --start 2026-04-13 --end 2026-10-12 --live
    python -m mizan.data.build_snapshot --name demo-v4 --tickers OGDC LUCK HBL FFC HUBC SYS --start 2026-04-13 --end 2026-12-08 \
        --announcements --reports --report-chunks 6 --live --prices-from database
    python -m mizan.data.build_snapshot --name demo-v5 --tickers <the KSE-100> --start 2026-04-13 --end 2026-12-08 --announcements --reports         --report-chunks 6 --live --prices-from database --names-file data/kse100_names.json --all-results-pages --cached-pdfs-only
"""

import argparse
import hashlib
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd

from mizan.data.snapshot import write_snapshot
from mizan.fetcher.config import FetchConfig
from mizan.fetcher.errors import CacheMiss, FetchError
from mizan.fetcher.results_table import FinancialResultsFetcher

ROOT = Path(__file__).resolve().parents[2]
STALE_DAYS = 4          # stored prices may end this many days before --end (a weekend or a holiday), not more


def database_url() -> str:
    """The reader URL, loaded the way the API loads it (environment first, then the root .env). Never printed."""
    from api.config import Settings     # a plain settings module (no web code); keeps one .env rule for the CLI and the API
    return Settings.from_env().database_url


def database_prices(start: date, end: date, history: Callable[[str], pd.DataFrame]) -> Callable[[str], pd.DataFrame]:
    """A per-ticker loader over evidence.prices: the start..end slice, validated like the cached prices. Raises FetchError (no URL in it)."""
    from mizan.data.evidence_db import EvidenceDbError
    from mizan.data.prices import validate_prices

    def load(ticker: str) -> pd.DataFrame:
        try:
            full = history(ticker)
        except EvidenceDbError as exc:
            raise FetchError(f"{ticker}: evidence.prices could not be read: {exc}") from None
        if full.empty:
            raise CacheMiss(f"{ticker}: no rows in evidence.prices")
        newest = full["date"].max()
        if newest < end - timedelta(days=STALE_DAYS):
            raise CacheMiss(f"{ticker}: evidence.prices ends on {newest}, more than {STALE_DAYS} days before --end {end}; "
                            f"run scripts/update_prices.py first")
        part = validate_prices(full[(full["date"] >= start) & (full["date"] <= end)], ticker, start, end)
        if part["volume"].isna().any():
            raise FetchError(f"{ticker}: a stored price row between {start} and {end} has no volume")
        return part
    return load


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--name", required=True, help="snapshot folder name, e.g. demo-v1")
    p.add_argument("--tickers", nargs="+", required=True)
    p.add_argument("--start", type=date.fromisoformat, help="first price date (needed unless --no-prices)")
    p.add_argument("--end", type=date.fromisoformat, help="last price date (needed unless --no-prices)")
    p.add_argument("--no-prices", action="store_true", help="skip the psxdata price loader")
    p.add_argument("--announcements", action="store_true", help="add PSX announcements and their PDF text (needs --start/--end)")
    p.add_argument("--reports", action="store_true", help="with --announcements: add narrative chunks of long reports")
    p.add_argument("--report-chunks", type=int, default=10, help="narrative chunks kept per report")
    p.add_argument("--live", action="store_true", help="allow network requests for missing data (default: cache only)")
    p.add_argument("--refresh-prices", action="store_true", help="re-fetch cached price histories (needs --live)")
    p.add_argument("--prices-from", choices=["cache", "database"], default="cache",
                   help="cache: psxdata through the local price cache (default); database: evidence.prices, read with MIZAN_DATABASE_URL")
    p.add_argument("--names-file", type=Path, help="ticker -> company names for the results page (default: data/ticker_names.json)")
    p.add_argument("--all-results-pages", action="store_true", help="merge every cached copy of the results page; drop results after --end")
    p.add_argument("--cached-pdfs-only", action="store_true", help="with --announcements: read cached PDFs only, download none")
    p.add_argument("--out-dir", type=Path, default=ROOT / "data" / "snapshots")
    args = p.parse_args(argv)
    if args.prices_from == "database" and (args.refresh_prices or args.no_prices):
        p.error("--prices-from database cannot be combined with --refresh-prices or --no-prices")
    if (not args.no_prices or args.announcements) and not (args.start and args.end):
        p.error("--start and --end are required unless --no-prices is given and --announcements is off")
    if args.all_results_pages and not args.end:
        p.error("--all-results-pages needs --end")
    if args.cached_pdfs_only and not args.announcements:
        p.error("--cached-pdfs-only needs --announcements")
    if args.reports and not args.announcements:
        p.error("--reports needs --announcements (the reports are found among the announcements)")

    tickers = [t.upper() for t in args.tickers]
    items, meta = [], {"tickers": tickers}

    config = FetchConfig(live=args.live)
    name_map = None
    if args.names_file:
        from mizan.fetcher.results_table import load_name_map
        name_map = load_name_map(args.names_file)
        meta["names_file"] = {"path": args.names_file.name, "sha256": hashlib.sha256(args.names_file.read_bytes()).hexdigest()}
    fetcher = FinancialResultsFetcher(config, name_map=name_map)
    if args.all_results_pages:
        result = fetcher.fetch(tickers, all_pages=True, until=args.end)
        meta["results_pages"] = "every cached copy, newest wins, none after --end"
    else:
        result = fetcher.fetch(tickers)
    items += result.items
    meta["results_fetcher_notes"] = result.warnings
    for w in result.warnings:
        print(f"note: {w}")
    print(f"financial results: {len(result.items)} items")

    if args.announcements:
        from mizan.fetcher.announcements import AnnouncementsFetcher
        handler = None
        if args.reports:
            from mizan.data.reports import chunk_items, deck_items, is_periodic_report, is_presentation

            def handler(row, path):
                if is_periodic_report(row.title):
                    return chunk_items(row.symbol, row.doc_id, row.day, row.title, path, max_chunks=args.report_chunks)
                if is_presentation(row.title):
                    return deck_items(row.symbol, row.doc_id, row.day, row.title, path)
                return []
        ann = AnnouncementsFetcher(config, args.start, args.end, long_document_handler=handler,
                                   download_pdfs=not args.cached_pdfs_only).fetch(tickers)
        if args.cached_pdfs_only:
            meta["announcement_pdfs"] = "cached only, none downloaded (the others keep their title only)"
        items += ann.items
        meta["announcements_window"] = [args.start.isoformat(), args.end.isoformat()]
        meta["announcements_notes"] = ann.warnings
        for w in ann.warnings:
            print(f"note: {w}")
        print(f"announcements: {sum(i.type == 'announcement' for i in ann.items)} items, "
              f"report chunks: {sum(i.type == 'report_section' for i in ann.items)}")

    raw_prices = {}
    if not args.no_prices:
        from mizan.data.prices import PSXDATA_VERSION, PriceLoader, prices_to_items
        if args.prices_from == "database":
            url = database_url()
            if not url:
                raise FetchError("--prices-from database needs MIZAN_DATABASE_URL (the reader URL)")
            from mizan.data.evidence_db import price_history_from_db
            load = database_prices(args.start, args.end, lambda t: price_history_from_db(url, t))
        else:
            loader = PriceLoader(config)
            load = lambda t: loader.load_prices(t, args.start, args.end, refresh=args.refresh_prices)  # noqa: E731
        for ticker in tickers:
            df = load(ticker)
            raw_prices[ticker] = df
            items += prices_to_items(ticker, df)
            print(f"{ticker}: {len(df)} trading days {df['date'].min()}..{df['date'].max()}")
        meta["price_range"] = [args.start.isoformat(), args.end.isoformat()]
        meta["psxdata_version"] = PSXDATA_VERSION
        if args.prices_from == "database":     # only then: cache-built manifests stay as they were
            meta["price_source"] = "evidence.prices (central database, appended by scripts/update_prices.py from psxdata)"

    snap = write_snapshot(items, args.out_dir / args.name, meta=meta)
    if raw_prices:  # raw price tables next to the items so the snapshot can be audited
        (snap / "raw").mkdir()
        for ticker, df in raw_prices.items():
            df.to_csv(snap / "raw" / f"{ticker}_prices.csv", index=False)

    print(f"wrote {len(items)} items to {snap}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FetchError as exc:   # blocked, cache miss, changed page ...: say what and stop, write nothing
        print(f"SNAPSHOT NOT WRITTEN ({type(exc).__name__}): {exc}", file=sys.stderr)
        sys.exit(1)
