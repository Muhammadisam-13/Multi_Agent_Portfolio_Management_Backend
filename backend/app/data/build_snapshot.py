# Adapted from Multi_Agent_Portfolio_Management_Backend/mizan/data/build_snapshot.py (commit ac2b73f): same shape (CLI,
# cache-only unless --live, snapshot written only when everything needed is there, raw price tables stored next to the
# items), with our loaders, indicators and macro context. Prompt 4a adds the qualitative sources (--qual).
"""Build a frozen evidence snapshot of prices, indicators and market context.

    python -m app.data.build_snapshot --name psx-2026-11 --tickers-file app/data/universe.json \
        --start 2026-09-01 --end 2026-11-10 --live

Without --live it reads the local cache only (data/cache/) and, if anything is missing, lists EVERY missing item and
writes nothing. With --live missing data is fetched once, politely (rate limit from FETCH_MIN_INTERVAL_S), and cached.
A refusal by PSX stops the run: nothing is written and nothing else is tried (decision D22).

Writes data/snapshots/<name>/items.jsonl, manifest.json and raw/prices/*.csv; only the manifest is committed.
"""

import argparse
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from app.core.config import Settings, get_settings
from app.data.fetch.client import PoliteClient
from app.data.fetch.errors import BlockedError, CacheMiss, FetchError
from app.data.qual.collect import collect_qual
from app.data.qual.history import collect_history
from app.data.quant.baserate import baserate_items
from app.data.quant.calendar import TradingCalendar
from app.data.quant.corporate_actions import find_events
from app.data.quant.indicators import IndicatorParams
from app.data.quant.items import indicator_items
from app.data.quant.limits import PriceLimitSchedule, limits_for
from app.data.quant.macro import MacroLoader, index_items
from app.data.quant.prices import PriceService, make_price_service, prices_to_items, slice_prices
from app.data.quant.sources import PSXDATA_VERSION
from app.data.tickers import load_universe, read_tickers_file
from app.evidence.snapshot import write_snapshot
from app.schemas import EvidenceItem


@dataclass
class BuildResult:
    items: list[EvidenceItem] = field(default_factory=list)
    raw_files: dict[str, bytes] = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)      # things a cache-only build could not find (required)
    warnings: list[str] = field(default_factory=list)


def params_from(settings: Settings) -> IndicatorParams:
    return IndicatorParams(limit_pct=settings.price_limit_pct, near_fraction=settings.price_limit_near_fraction,
                           jump_tolerance_pct=settings.jump_tolerance_pct, limit_schedule=PriceLimitSchedule(settings.price_limit_schedule),
                           adjust_residual_pct=settings.adjust_residual_pct)


def build(settings: Settings, service: PriceService, macro: MacroLoader | None, tickers: list[str], start: date, end: date,
          refresh: bool = False, universe_path: Path | None = None, log=print, qual: bool = False, qual_live: bool = False,
          qual_client=None, qual_only: set[str] | None = None, now=None) -> BuildResult:      # qual_only: sources refreshed LIVE (None = all)
    """Collect every item for [start, end]. Raises BlockedError at once; collects other problems per ticker."""
    res = BuildResult()
    universe = load_universe(universe_path) if universe_path else load_universe()
    params = params_from(settings)
    histories = {}
    for t in tickers:
        try:
            h = service.load_history(t, "stock", refresh=refresh, needed_until=end)
        except BlockedError:
            raise
        except CacheMiss as exc:
            res.missing.append(f"prices {t}: {exc}")
            continue
        except FetchError as exc:
            res.missing.append(f"prices {t}: {type(exc).__name__}: {exc}")
            continue
        df = slice_prices(h.df, None, end)                  # nothing after `end` enters the snapshot
        res.warnings += list(h.warnings)
        if df.empty or not ((df["date"] >= start).any()):
            res.warnings.append(f"{t}: no price rows between {start} and {end} (newest {h.df['date'].max()}); skipped")
            continue
        histories[t] = (h, df)
        log(f"{t}: {int((df['date'] >= start).sum())} trading days in window, history {df['date'].min()}..{df['date'].max()} "
            f"from {h.source} ({'cache' if h.from_cache else 'live'})")

    calendar = TradingCalendar.from_frames(df for _, df in histories.values())

    benchmark, index_status = None, {}
    for idx in universe.indices:
        try:
            h = service.load_history(idx.code, "index", refresh=refresh, needed_until=end)
            df = slice_prices(h.df, None, end)
            res.warnings += list(h.warnings)
            index_status[idx.code] = f"ok ({len(df)} rows from {h.source})"
            res.items += index_items(idx.code, idx.name, df, h.source, h.source_url, start, end)
            res.raw_files[f"prices/{idx.code}.csv"] = df.to_csv(index=False, lineterminator="\n").encode("utf-8")
            if idx.role == "benchmark":
                benchmark = df.set_index("date")["close"]
        except BlockedError:
            raise
        except FetchError as exc:
            index_status[idx.code] = f"unavailable: {type(exc).__name__}: {exc}"
    if benchmark is None:
        res.warnings.append("KSE-100 history unavailable: relative strength is not computed")

    sources_used = {}
    if macro is not None:
        macro.calendar = calendar          # PSX holidays seen in the cached histories decide the one-day lag
    for t, (h, df) in histories.items():
        sources_used[t] = h.source
        res.items += prices_to_items(t, df, h.source, h.source_url, start, end, settings.price_limit_pct, settings.jump_tolerance_pct,
                                       params.limit_schedule, settings.adjust_residual_pct)
        res.items += indicator_items(t, df, benchmark, h.source, h.source_url, start, end, params)
        res.items += baserate_items(t, df, h.source, h.source_url, start, end, params)
        res.raw_files[f"prices/{t}.csv"] = df.to_csv(index=False, lineterminator="\n").encode("utf-8")

    corporate_actions = {}
    for t, (h, df) in histories.items():
        ev = find_events(df, limits_for(df["date"], settings.price_limit_pct, params.limit_schedule),
                         settings.jump_tolerance_pct, settings.adjust_residual_pct)
        if ev:
            corporate_actions[t] = [e.label for e in ev]

    macro_unavailable, macro_ok = {}, {}
    if macro is not None:
        mres = macro.load(start, end)
        res.items += mres.items
        macro_unavailable = mres.unavailable()
        macro_ok = {k: v.items for k, v in mres.availability.items() if v.available}
        for k, v in mres.availability.items():
            if v.available and v.message:
                res.warnings.append(f"{k}: {v.message}")

    qual_meta: dict = {"included": False}
    if qual:
        # Live: first refresh the sources that one request can refresh (the items it returns are not used: they come from the cache below, so a
        # live build and a cache-only rebuild read the same thing). Then ALWAYS read every cached copy (app.data.qual.history): the page cache is keyed
        # by the window a run asked for, so a window-keyed read cannot see the year-long announcement backfill or GDELT copies of another span.
        live_report: dict = {}
        if qual_live:
            lq = collect_qual(settings, tickers, start, end, live=True, universe=universe, calendar=calendar, client=qual_client,
                              only=qual_only, now=now)
            live_report = {"refreshed": sorted(qual_only) if qual_only is not None else "all", "blocked": lq.blocked,
                           "sources": {k: {"status": v.status, "message": v.message[:300]} for k, v in sorted(lq.sources.items())}}
            res.warnings += [f"qualitative live fetch: {b}" for b in lq.blocked]
        q = collect_history(settings, tickers, start, end, universe, calendar, now=now)
        res.items += q.items
        # a qualitative source that is not cached is optional context: it is a warning (and the manifest says so), because a live
        # build that a source partly refused must be rebuildable from its cache. Nothing cached at all is a missing input.
        if q.missing and not q.items:
            res.missing += [f"qualitative: {m}" for m in q.missing]
        else:
            res.warnings += [f"qualitative source not cached: {m}" for m in q.missing]
        res.warnings += q.warnings
        qual_meta = {"included": True, "live": qual_live, "read_from": "every cached copy (app.data.qual.history)", "live_fetch": live_report,
                     **q.manifest(), "counts": q.counts()}

    res.meta = {
        "tickers": tickers, "window": [start.isoformat(), end.isoformat()], "price_source_setting": settings.price_source,
        "price_source_used": sources_used, "psxdata_version": PSXDATA_VERSION, "price_limit_pct": settings.price_limit_pct,
        "price_limit_schedule": [[d.isoformat(), p] for d, p in settings.price_limit_schedule],
        "corporate_actions": corporate_actions,
        "indices": index_status, "macro_available": macro_ok, "macro_unavailable": macro_unavailable,
        "qual": qual_meta, "warnings": res.warnings,
    }
    return res


def main(argv=None, settings: Settings | None = None, service: PriceService | None = None, macro: MacroLoader | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--name", required=True, help="snapshot folder name, e.g. psx-2026-11")
    p.add_argument("--tickers-file", type=Path, required=True, help="universe JSON or a text file with one ticker per line")
    p.add_argument("--start", type=date.fromisoformat, required=True, help="first item date (YYYY-MM-DD)")
    p.add_argument("--end", type=date.fromisoformat, required=True, help="last item date; nothing later enters the snapshot")
    p.add_argument("--live", action="store_true", help="allow network requests for missing data (default: cache only)")
    p.add_argument("--refresh-prices", action="store_true", help="re-fetch cached price histories (needs --live)")
    p.add_argument("--no-macro", action="store_true", help="skip USD/PKR and global series")
    p.add_argument("--qual", action="store_true", help="also add announcements, results, news and global tone, read from every cached copy (with --live, "
                   "first refresh GDELT, the results table and the news feed; the PSX announcement lists come from the backfill, see --qual-refresh-announcements)")
    p.add_argument("--qual-refresh-announcements", action="store_true",
                   help="with --qual --live: also re-fetch the PSX announcement lists of the window (about 3 requests per ticker); the default relies on the year-long backfill")
    p.add_argument("--out-dir", type=Path, default=None)
    args = p.parse_args(argv)
    if args.start > args.end:
        p.error("--start is after --end")
    if args.refresh_prices and not args.live:
        p.error("--refresh-prices needs --live")
    if args.qual_refresh_announcements and not (args.qual and args.live):
        p.error("--qual-refresh-announcements needs --qual and --live")

    settings = settings or get_settings()
    out_dir = args.out_dir or settings.data_dir / "snapshots"
    if (out_dir / args.name).exists():
        print(f"SNAPSHOT NOT WRITTEN: {out_dir / args.name} already exists (snapshots are never overwritten; pick a new --name)", file=sys.stderr)
        return 1
    tickers = read_tickers_file(args.tickers_file)
    service = service or make_price_service(settings, live=args.live)
    if macro is None and not args.no_macro:
        macro = MacroLoader(settings, PoliteClient(settings, live=args.live), TradingCalendar(), live=args.live)

    try:
        refresh = {"psx_results", "dawn_business", "gdelt_tone"} | ({"psx_announcements"} if args.qual_refresh_announcements else set())
        res = build(settings, service, macro, tickers, args.start, args.end, args.refresh_prices, qual=args.qual, qual_live=args.live,
                    qual_only=refresh)
    except BlockedError as exc:
        print(f"SNAPSHOT NOT WRITTEN (BlockedError): {exc}\nStopped; nothing else was tried.", file=sys.stderr)
        return 2
    for w in res.warnings:
        print(f"note: {w}")
    if res.missing:
        print("SNAPSHOT NOT WRITTEN. Missing from the local cache (run with --live once):", file=sys.stderr)
        for m in res.missing:
            print(f"  - {m}", file=sys.stderr)
        return 1
    snap = write_snapshot(res.items, out_dir / args.name, meta=res.meta, raw_files=res.raw_files)
    print(f"wrote {len(res.items)} items to {snap}")
    for k, v in res.meta["macro_unavailable"].items():
        print(f"macro unavailable: {k}: {v}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FetchError as exc:
        print(f"SNAPSHOT NOT WRITTEN ({type(exc).__name__}): {exc}", file=sys.stderr)
        sys.exit(1)
