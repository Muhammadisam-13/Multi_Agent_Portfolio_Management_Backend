"""Append new daily prices of the KSE-100 stocks to evidence.prices (decision D23). Append-only: never deletes, shortens or overwrites a row.

    venv\\Scripts\\python.exe scripts\\update_prices.py --list-only                 # show the stored KSE-100 list (fetched once if missing)
    venv\\Scripts\\python.exe scripts\\update_prices.py --list-only --refresh-list  # fetch the list again and say what changed
    venv\\Scripts\\python.exe scripts\\update_prices.py --dry-run --tickers OGDC HBL # fetch and compare, write nothing anywhere
    venv\\Scripts\\python.exe scripts\\update_prices.py                             # every ticker of the stored list

Run it from the backend folder. Writing needs MIZAN_WRITER_DATABASE_URL (environment first, else .env); a dry run reads with it, or with
MIZAN_DATABASE_URL when no writer URL is set. URLs and passwords are never printed.

What it does, per ticker, one at a time with the fetcher's throttle (FetchConfig.min_interval_s between requests, no retries of ours on top
of psxdata's own):
  1. fetch the whole history psxdata returns (one request; PSX serves a rolling ten-year window) and validate it (mizan.data.prices);
  2. read the ticker's stored rows; rows newer than the newest stored date are appended (a new ticker gets its whole history);
  3. rows on or before that date are only compared: rows that differ from the stored ones, and PSX rows missing from the database, are
     counted and reported, never written. A shorter history from PSX changes nothing that is stored.
Today's row (Pakistan time) is appended only after CLOSE_CUTOFF_PKT: before that it may be an intraday value, and an append-only table could
never correct it. The insert itself is ON CONFLICT DO NOTHING and the ticker's newest date is re-checked in the same transaction.

It writes only to the database and to data/kse100.json (the list, written when missing or with --refresh-list); never to the local price
cache (data/cache/prices) or a snapshot. A ticker that fails is logged with its error type and the run goes on; a refusal by PSX
(BlockedError: 403 or 429) stops the run, as in the snapshot builder. Exit code 1 when more than MAX_FAILURES tickers fail or the run was
stopped. The API never runs this (D11); there is no schedule.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Protocol

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd  # noqa: E402

from mizan.data.evidence_db import PRICE_DDL, SCHEMA, EvidenceDbError  # noqa: E402
from mizan.data.prices import PSXDATA_VERSION, _psxdata_history, validate_history  # noqa: E402
from mizan.fetcher.client import Throttle  # noqa: E402
from mizan.fetcher.config import FetchConfig  # noqa: E402
from mizan.fetcher.errors import BlockedError, FetchError, ServerError, StructureChangedError  # noqa: E402

WRITER_ENV, READER_ENV = "MIZAN_WRITER_DATABASE_URL", "MIZAN_DATABASE_URL"
LIST_PATH = ROOT / "data" / "kse100.json"
INDEX = "KSE100"
MARKERS = ("XD",)                       # PSX appends XD to a symbol on its ex-dividend day (seen: SNGPXD, THCCLXD on 2026-12-08)
MIN_LIST_SIZE = 90                      # a KSE-100 list shorter than this is treated as a broken page
MAX_FAILURES = 5
PKT = timezone(timedelta(hours=5))      # Pakistan has no daylight saving time
CLOSE_CUTOFF_PKT = 18                   # hour (PKT) after which today's row counts as final; PSX closes in the afternoon
PRICE_TOLERANCE = 1e-6                  # stored and fetched prices closer than this are the same
SOURCE = "psxdata"
FIELDS = ("open", "high", "low", "close", "volume", "is_anomaly")

# The only SQL that changes data. No UPDATE and no DELETE anywhere in this script (a test checks it).
APPEND_SQL = (f"INSERT INTO {SCHEMA}.prices (ticker, date, open, high, low, close, volume, is_anomaly, source, fetched_at) "
              "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (ticker, date) DO NOTHING")
READ_SQL = f"SELECT date, open, high, low, close, volume, is_anomaly FROM {SCHEMA}.prices WHERE ticker = %s"
NEWEST_SQL = f"SELECT max(date) FROM {SCHEMA}.prices WHERE ticker = %s"
COUNT_AFTER_SQL = f"SELECT count(*) FROM {SCHEMA}.prices WHERE ticker = %s AND date > %s"
STATS_SQL = f"SELECT count(*), pg_total_relation_size('{SCHEMA}.prices') FROM {SCHEMA}.prices"

Row = tuple                             # (open, high, low, close, volume or None, is_anomaly)


# --- the KSE-100 list ---------------------------------------------------------------

def strip_marker(symbol: str, known: set[str] | None = None) -> str:
    """SNGPXD -> SNGP. With `known` (PSX's symbol list), a symbol that is itself listed is kept as it is."""
    symbol = symbol.strip().upper()
    if known is not None and symbol in known:
        return symbol
    for marker in MARKERS:
        if symbol.endswith(marker) and len(symbol) > len(marker):
            return symbol[: -len(marker)]
    return symbol


def _psxdata(call: Callable, what: str):
    """One psxdata call with its errors mapped to the fetcher's (no retries added)."""
    import psxdata
    from psxdata.exceptions import PSXAuthError, PSXConnectionError, PSXParseError, PSXRateLimitError, PSXServerError

    if psxdata.__version__ != PSXDATA_VERSION:
        raise FetchError(f"psxdata {psxdata.__version__} is installed but {PSXDATA_VERSION} is pinned")
    try:
        return call(psxdata)
    except PSXAuthError as exc:
        raise BlockedError(f"{what}: PSX refused the request (403, X-Req-Id token not accepted)") from exc
    except PSXRateLimitError as exc:
        raise BlockedError(f"{what}: PSX rate-limited the request (429)") from exc
    except (PSXConnectionError, PSXServerError) as exc:
        raise ServerError(f"{what}: PSX could not be reached") from exc
    except PSXParseError as exc:
        raise StructureChangedError(f"{what}: PSX's response could not be parsed") from exc


def psxdata_index() -> list[str]:
    df = _psxdata(lambda p: p.indices(INDEX, cache=False), f"index {INDEX}")
    if df is None or df.empty or "symbol" not in df.columns:
        raise StructureChangedError(f"index {INDEX}: no constituent table")
    return [str(s) for s in df["symbol"]]


def psxdata_symbols() -> set[str]:
    df = _psxdata(lambda p: p.symbols(cache=False), "symbol list")
    if df is None or df.empty or "symbol" not in df.columns:
        raise StructureChangedError("symbol list: no table")
    return {str(s).strip().upper() for s in df["symbol"]}


def build_list(raw: list[str], known: set[str] | None, fetched: datetime) -> dict:
    symbols, shown_as = [], {}
    for r in raw:
        s = strip_marker(r, known)
        symbols.append(s)
        if s != r.strip().upper():
            shown_as[s] = r.strip()
    if len(set(symbols)) != len(symbols):
        raise StructureChangedError(f"index {INDEX}: duplicate symbols after removing the ex-dividend marker")
    if len(symbols) < MIN_LIST_SIZE:
        raise StructureChangedError(f"index {INDEX}: only {len(symbols)} symbols (expected about 100)")
    unknown = sorted(set(symbols) - known) if known is not None else []
    return {"index": INDEX, "fetched_utc": fetched.astimezone(timezone.utc).isoformat(timespec="seconds"),
            "source": f"psxdata {PSXDATA_VERSION}: indices('{INDEX}'), ex-dividend marker removed",
            "count": len(symbols), "symbols": sorted(symbols), "shown_as": shown_as, "not_in_symbol_list": unknown}


def get_list(path: Path, refresh: bool, dry_run: bool, fetch_index: Callable[[], list[str]],
             fetch_symbols: Callable[[], set[str]], throttle: Throttle, now: datetime, out) -> dict:
    """The stored list; fetched when missing or with refresh. Written unless dry_run."""
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if old is not None and not refresh:
        return old
    throttle.wait()
    raw = fetch_index()
    throttle.wait()
    new = build_list(raw, fetch_symbols(), now)
    if old is not None:
        added, removed = sorted(set(new["symbols"]) - set(old["symbols"])), sorted(set(old["symbols"]) - set(new["symbols"]))
        print(f"list refreshed: {len(added)} added {added}, {len(removed)} removed {removed} (previous list fetched {old['fetched_utc']})", file=out)
    if dry_run:
        print("DRY RUN: the list is not written", file=out)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(new, indent=2) + "\n", encoding="utf-8")
    return new


# --- comparing a fetched history with the stored rows (pure) ----------------------------

@dataclass
class Plan:
    after: date | None                      # newest stored date (None: the ticker is new)
    new: list[tuple[date, Row]]             # rows to append, oldest first
    overlap: int = 0                        # fetched rows that are also stored
    differ: list[tuple[date, list[str]]] = field(default_factory=list)   # stored rows PSX now prints differently (date, fields)
    missing_older: int = 0                  # PSX rows on or before `after` that the database lacks (not added: append-only)
    held_back: int = 0                      # today's row before the close cutoff


def frame_rows(df: pd.DataFrame, ticker: str) -> list[tuple[date, Row]]:
    out = []
    for r in df.itertuples(index=False):
        prices = (float(r.open), float(r.high), float(r.low), float(r.close))
        if any(math.isnan(p) for p in prices):
            raise StructureChangedError(f"{ticker}: a row on {r.date} has no price")
        out.append((r.date, (*prices, None if pd.isna(r.volume) else int(r.volume), bool(r.is_anomaly))))
    return out


def same(a: Row, b: Row) -> list[str]:
    """Names of the fields that differ."""
    diff = []
    for name, x, y in zip(FIELDS, a, b):
        if name in ("open", "high", "low", "close"):
            if abs(float(x) - float(y)) > PRICE_TOLERANCE:
                diff.append(name)
        elif x != y:
            diff.append(name)
    return diff


def plan(fetched: list[tuple[date, Row]], stored: dict[date, Row], last_final_day: date) -> Plan:
    after = max(stored) if stored else None
    p = Plan(after=after, new=[])
    for d, row in fetched:
        if after is not None and d <= after:
            if d in stored:
                p.overlap += 1
                fields = same(stored[d], row)
                if fields:
                    p.differ.append((d, fields))
            else:
                p.missing_older += 1
        elif d > last_final_day:
            p.held_back += 1
        else:
            p.new.append((d, row))
    p.new.sort(key=lambda x: x[0])
    return p


def last_final_day(now: datetime) -> date:
    """Today (PKT) once the close cutoff has passed, else yesterday."""
    local = now.astimezone(PKT)
    return local.date() if local.hour >= CLOSE_CUTOFF_PKT else local.date() - timedelta(days=1)


# --- the table ------------------------------------------------------------------------

class PriceTable(Protocol):
    def read(self, ticker: str) -> dict[date, Row]: ...
    def append(self, ticker: str, rows: list[tuple[date, Row]], after: date | None, fetched_at: datetime) -> int: ...
    def stats(self) -> tuple[int, int]: ...


class PgPriceTable:
    """evidence.prices over psycopg: one short connection per call. read_only refuses append and runs reads in a READ ONLY transaction."""

    def __init__(self, url: str, read_only: bool):
        self.url, self.read_only = url, read_only

    def _run(self, work):
        from mizan.data.evidence_db import _psycopg
        psycopg = _psycopg()
        try:
            with psycopg.connect(self.url, autocommit=False, connect_timeout=20) as conn, conn.cursor() as cur:
                if self.read_only:
                    cur.execute("SET TRANSACTION READ ONLY")
                result = work(cur)
                conn.commit()
                return result
        except psycopg.Error as exc:
            raise EvidenceDbError(f"database error ({type(exc).__name__}, sqlstate {getattr(exc, 'sqlstate', None)}). "
                                  "Nothing was committed for this call.") from None

    def ensure_table(self) -> None:
        if not self.read_only:
            self._run(lambda cur: cur.execute(PRICE_DDL))

    def read(self, ticker: str) -> dict[date, Row]:
        def work(cur):
            cur.execute(READ_SQL, (ticker,))
            return {r[0]: (float(r[1]), float(r[2]), float(r[3]), float(r[4]), r[5], bool(r[6])) for r in cur.fetchall()}
        return self._run(work)

    def append(self, ticker: str, rows: list[tuple[date, Row]], after: date | None, fetched_at: datetime) -> int:
        if self.read_only:
            raise EvidenceDbError("read-only table: append refused")
        if after is not None and any(d <= after for d, _ in rows):
            raise EvidenceDbError(f"{ticker}: refusing to write a row on or before the stored newest date {after}")

        def work(cur):
            cur.execute(NEWEST_SQL, (ticker,))
            if cur.fetchone()[0] != after:
                raise EvidenceDbError(f"{ticker}: the stored rows changed while this run read them; nothing written")
            cur.executemany(APPEND_SQL, [(ticker, d, *row, SOURCE, fetched_at) for d, row in rows])
            cur.execute(COUNT_AFTER_SQL, (ticker, after or date(1900, 1, 1)))
            return cur.fetchone()[0]
        return self._run(work)

    def stats(self) -> tuple[int, int]:
        def work(cur):
            cur.execute(STATS_SQL)
            n, size = cur.fetchone()
            return int(n), int(size)
        return self._run(work)


# --- the run --------------------------------------------------------------------------

@dataclass
class Result:
    ticker: str
    status: str                             # ok | failed | not_attempted
    added: int = 0
    newest: date | None = None              # newest date stored after this run (or that would be, in a dry run)
    error: str = ""                         # "<step>: <ExceptionType>" only, never the message
    plan: Plan | None = None


def fetch_history(ticker: str) -> pd.DataFrame:
    return _psxdata_history(ticker)


def update(tickers: Iterable[str], fetch: Callable[[str], pd.DataFrame], table: PriceTable, throttle: Throttle,
           now: Callable[[], datetime], dry_run: bool, out) -> tuple[list[Result], bool]:
    """Returns (results, stopped). stopped: PSX refused a request, so the remaining tickers were not attempted."""
    results: list[Result] = []
    todo = list(dict.fromkeys(t.upper() for t in tickers))
    for i, ticker in enumerate(todo):
        step = "fetch"
        try:
            throttle.wait()
            df = fetch(ticker)
            step = "validate"
            stamp = now()
            fetched = frame_rows(validate_history(df, ticker, today=stamp.astimezone(PKT).date()), ticker)
            step = "read"
            stored = table.read(ticker)
            p = plan(fetched, stored, last_final_day(stamp))
            added = 0
            if p.new and not dry_run:
                step = "write"
                added = table.append(ticker, p.new, p.after, stamp)
                if added != len(p.new):
                    raise EvidenceDbError(f"{ticker}: {added} rows stored, {len(p.new)} sent")
            elif dry_run:
                added = len(p.new)
            newest = max([d for d, _ in p.new] + ([p.after] if p.after else []), default=None)
            results.append(Result(ticker, "ok", added, newest, plan=p))
        except BlockedError as exc:
            results.append(Result(ticker, "failed", error=f"{step}: {type(exc).__name__}"))
            _log(results[-1], dry_run, out)
            rest = todo[i + 1:]
            results += [Result(t, "not_attempted") for t in rest]
            print(f"STOPPED: PSX refused a request ({type(exc).__name__}); {len(rest)} tickers not attempted", file=out)
            return results, True
        except Exception as exc:            # one ticker must not stop the others; only the type is shown (a message could hold a URL)
            results.append(Result(ticker, "failed", error=f"{step}: {type(exc).__name__}"))
        _log(results[-1], dry_run, out)
    return results, False


def _log(r: Result, dry_run: bool, out) -> None:
    if r.status != "ok":
        print(f"  {r.ticker:9} FAILED  {r.error}", file=out)
        return
    p = r.plan
    verb = "would add" if dry_run else "added"
    line = f"  {r.ticker:9} ok      {verb} {r.added:5} rows  newest {r.newest}"
    line += f"  (stored to {p.after}; {p.overlap} overlapping, {len(p.differ)} differ)" if p.after else "  (new ticker)"
    if p.differ:
        fields = sorted({f for _, fs in p.differ for f in fs})
        line += f"  DIFFER in {fields}, e.g. {', '.join(str(d) for d, _ in p.differ[:3])}; stored rows kept"
    if p.missing_older:
        line += f"  {p.missing_older} older PSX rows not in the database (not added)"
    if p.held_back:
        line += f"  {p.held_back} row(s) for today held back until {CLOSE_CUTOFF_PKT}:00 PKT"
    print(line, file=out)


def summary(results: list[Result], seconds: float, before: tuple[int, int] | None, after: tuple[int, int] | None,
            dry_run: bool, stopped: bool, out) -> int:
    ok = [r for r in results if r.status == "ok"]
    failed = [r for r in results if r.status == "failed"]
    skipped = [r for r in results if r.status == "not_attempted"]
    differ = sum(len(r.plan.differ) for r in ok)
    print(f"{'DRY RUN, nothing written. ' if dry_run else ''}{len(ok)} ok, {len(failed)} failed, {len(skipped)} not attempted; "
          f"{sum(r.added for r in ok)} rows {'would be ' if dry_run else ''}added; {differ} stored rows differ from PSX (kept); "
          f"{seconds:.0f} s", file=out)
    if before and after:
        print(f"evidence.prices: {before[0]} -> {after[0]} rows, {before[1] / 1e6:.2f} -> {after[1] / 1e6:.2f} MB "
              f"(+{(after[1] - before[1]) / 1e6:.2f} MB)", file=out)
    if failed:
        print(f"failed: {', '.join(f'{r.ticker} ({r.error})' for r in failed)}", file=out)
    return 1 if stopped or len(failed) > MAX_FAILURES else 0


def database_url(dry_run: bool, env_file: Path) -> str:
    from setup_supabase_evidence import read_env_file, setting
    values = read_env_file(env_file, (WRITER_ENV, READER_ENV))
    url = setting(WRITER_ENV, values)
    if not url and dry_run:
        url = setting(READER_ENV, values)
    return url


def main(argv: list[str] | None = None, *, table: PriceTable | None = None, fetch: Callable[[str], pd.DataFrame] = fetch_history,
         fetch_index: Callable[[], list[str]] = psxdata_index, fetch_symbols: Callable[[], set[str]] = psxdata_symbols,
         throttle: Throttle | None = None, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
         list_path: Path = LIST_PATH, out=None) -> int:
    out = out or sys.stdout
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--tickers", nargs="+", help="these tickers instead of the stored KSE-100 list")
    p.add_argument("--dry-run", action="store_true", help="fetch and compare, write nothing (database or list file)")
    p.add_argument("--list-only", action="store_true", help="only show the KSE-100 list (fetching it if missing); no prices")
    p.add_argument("--refresh-list", action="store_true", help="fetch the KSE-100 list again")
    p.add_argument("--env-file", default=".env")
    args = p.parse_args(argv)
    # psxdata logs "dates not in chronological order" and "OHLC constraint violated ... flagged" without the ticker; the flag is stored per row
    logging.getLogger("psxdata").setLevel(logging.ERROR)

    throttle = throttle or Throttle(FetchConfig().min_interval_s)
    started = time.monotonic()
    try:
        if args.tickers and not (args.list_only or args.refresh_list):
            tickers = [strip_marker(t) for t in args.tickers]
        else:
            kse = get_list(list_path, args.refresh_list, args.dry_run, fetch_index, fetch_symbols, throttle, now(), out)
            print(f"{kse['index']} list: {kse['count']} symbols, fetched {kse['fetched_utc']}"
                  + (f"; shown with a marker: {kse['shown_as']}" if kse["shown_as"] else ""), file=out)
            if args.list_only:
                print(" ".join(kse["symbols"]), file=out)
                return 0
            tickers = [strip_marker(t) for t in args.tickers] if args.tickers else kse["symbols"]
    except FetchError as exc:
        print(f"error: the {INDEX} list could not be fetched ({type(exc).__name__}); nothing was changed", file=out)
        return 1

    if table is None:
        url = database_url(args.dry_run, Path(args.env_file))
        if not url:
            print(f"error: {WRITER_ENV} is not set (the writer URL){f' and neither is {READER_ENV}' if args.dry_run else ''}.", file=out)
            return 1
        table = PgPriceTable(url, read_only=args.dry_run)
        try:
            table.ensure_table()
        except EvidenceDbError as exc:
            print(f"error: {exc}", file=out)
            return 1

    print(f"{'DRY RUN: ' if args.dry_run else ''}{len(tickers)} tickers, one request every {throttle.min_interval_s:g} s", file=out)
    try:
        before = None if args.dry_run else table.stats()
    except EvidenceDbError as exc:
        print(f"error: {exc}", file=out)
        return 1
    results, stopped = update(tickers, fetch, table, throttle, now, args.dry_run, out)
    try:
        after = None if args.dry_run else table.stats()
    except EvidenceDbError:
        after = None
    return summary(results, time.monotonic() - started, before, after, args.dry_run, stopped, out)


if __name__ == "__main__":
    sys.exit(main())
