"""Copy a frozen snapshot into the `evidence` schema of the central Postgres (decision D23) and read it back.

Three tables, created by `mizan_writer` (so `mizan_reader` can SELECT them through the default privileges the setup script sets):
    evidence.snapshots   one row per snapshot: the manifest facts (name, created_utc, item_count, items_sha256, date range)
    evidence.items       the EvidenceItem fields plus the snapshot name; primary key (snapshot_name, id)
    evidence.prices      daily OHLCV rows per ticker (not tied to a snapshot); primary key (ticker, date), upserted on re-load

A snapshot in the database is as immutable as one on disk: loading a name that is already there is refused.
Reading back rebuilds the exact bytes of items.jsonl and checks their sha256 against the stored one, so a damaged or edited copy is refused.
Nothing here prints a URL or a password. psycopg is imported lazily so the file-based path never needs a database driver.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from mizan.data.prices import PRICE_COLUMNS, PriceCache, PriceRow, price_window, validate_history
from mizan.data.snapshot import verify_snapshot
from mizan.fetcher.errors import CacheMiss, StructureChangedError
from mizan.retrieval.bundle import load_items
from mizan.schemas import EvidenceItem

SCHEMA = "evidence"

DDL = (
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.snapshots (
    name         text PRIMARY KEY,
    created_utc  text,
    item_count   integer NOT NULL,
    items_sha256 text NOT NULL,
    date_min     date,
    date_max     date,
    manifest     jsonb NOT NULL,
    loaded_at    timestamptz NOT NULL DEFAULT now()
)""",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.items (
    snapshot_name text NOT NULL REFERENCES {SCHEMA}.snapshots(name) ON DELETE CASCADE,
    id            text NOT NULL,
    ticker        text NOT NULL CHECK (ticker = upper(ticker)),
    source        text NOT NULL,
    type          text NOT NULL,
    date          date NOT NULL,
    text          text NOT NULL,
    PRIMARY KEY (snapshot_name, id)
)""",
    f"CREATE INDEX IF NOT EXISTS items_ticker_date ON {SCHEMA}.items (snapshot_name, ticker, date)",
)


PRICE_DDL = f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.prices (
    ticker     text NOT NULL CHECK (ticker = upper(ticker)),
    date       date NOT NULL,
    open       double precision NOT NULL,
    high       double precision NOT NULL,
    low        double precision NOT NULL,
    close      double precision NOT NULL,
    volume     bigint,
    is_anomaly boolean NOT NULL,
    source     text NOT NULL,
    fetched_at timestamptz NOT NULL,
    PRIMARY KEY (ticker, date)
)"""

PRICE_UPSERT = (
    f"INSERT INTO {SCHEMA}.prices (ticker, date, open, high, low, close, volume, is_anomaly, source, fetched_at) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (ticker, date) DO UPDATE SET open = EXCLUDED.open, high = EXCLUDED.high, low = EXCLUDED.low, close = EXCLUDED.close, "
    "volume = EXCLUDED.volume, is_anomaly = EXCLUDED.is_anomaly, source = EXCLUDED.source, fetched_at = EXCLUDED.fetched_at "
    f"WHERE EXCLUDED.fetched_at >= {SCHEMA}.prices.fetched_at"      # an older cache never overwrites newer rows
)


class EvidenceDbError(Exception):
    """A readable message that never contains a URL or a password."""


def _psycopg():
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover
        raise EvidenceDbError("psycopg is not installed: pip install -r requirements.txt") from exc
    return psycopg


def jsonl_bytes(items: list[EvidenceItem]) -> bytes:
    """The exact bytes write_snapshot puts in items.jsonl for these items (sorted by ticker, date, id)."""
    ordered = sorted(items, key=lambda it: (it.ticker, it.date, it.id))
    return "".join(json.dumps(it.to_dict(), ensure_ascii=False) + "\n" for it in ordered).encode("utf-8")


def load_snapshot_to_db(folder: str | Path, url: str, name: str | None = None) -> dict:
    """Verify the snapshot folder, then copy it into the database in ONE transaction. Returns {"name", "items"}.

    Refuses to overwrite: if the name already exists nothing is changed.
    """
    folder = Path(folder)
    name = name or folder.name
    try:
        verify_snapshot(folder)
        items = load_items(folder / "items.jsonl")
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, KeyError) as exc:
        raise EvidenceDbError(f"snapshot '{folder.name}' is not usable: {exc}") from None
    psycopg = _psycopg()
    dates = [i.date for i in items]
    try:
        with psycopg.connect(url, autocommit=False, connect_timeout=20) as conn, conn.cursor() as cur:
            for stmt in DDL:
                cur.execute(stmt)
            cur.execute(f"SELECT 1 FROM {SCHEMA}.snapshots WHERE name = %s", (name,))
            if cur.fetchone():
                raise EvidenceDbError(f"snapshot '{name}' is already in the database; snapshots are never overwritten (use a new name).")
            cur.execute(
                f"INSERT INTO {SCHEMA}.snapshots (name, created_utc, item_count, items_sha256, date_min, date_max, manifest) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)",
                (name, manifest.get("created_utc"), len(items), manifest["items_sha256"],
                 min(dates) if dates else None, max(dates) if dates else None, json.dumps(manifest)),
            )
            cur.executemany(
                f"INSERT INTO {SCHEMA}.items (snapshot_name, id, ticker, source, type, date, text) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [(name, i.id, i.ticker, i.source, i.type, i.date, i.text) for i in items],
            )
            conn.commit()
    except psycopg.Error as exc:
        raise EvidenceDbError(f"database error ({type(exc).__name__}, sqlstate {getattr(exc, 'sqlstate', None)}). Nothing was committed.") from None
    return {"name": name, "items": len(items)}


def read_snapshot_from_db(name: str, url: str) -> tuple[list[EvidenceItem], dict]:
    """The snapshot's items and manifest, checked against the stored sha256 and item count. Raises EvidenceDbError."""
    psycopg = _psycopg()
    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=20) as conn, conn.cursor() as cur:
            cur.execute(f"SELECT item_count, items_sha256, manifest FROM {SCHEMA}.snapshots WHERE name = %s", (name,))
            row = cur.fetchone()
            if row is None:
                raise EvidenceDbError(f"snapshot '{name}' is not in the database.")
            count, sha, manifest = row
            cur.execute(f"SELECT id, ticker, source, type, date, text FROM {SCHEMA}.items WHERE snapshot_name = %s", (name,))
            items = [EvidenceItem(id=r[0], ticker=r[1], source=r[2], type=r[3], date=r[4], text=r[5]) for r in cur.fetchall()]
    except psycopg.Error as exc:
        raise EvidenceDbError(f"database error ({type(exc).__name__}, sqlstate {getattr(exc, 'sqlstate', None)}).") from None
    if len(items) != count:
        raise EvidenceDbError(f"snapshot '{name}': {len(items)} items in the database but the manifest says {count}.")
    actual = hashlib.sha256(jsonl_bytes(items)).hexdigest()
    if actual != sha:
        raise EvidenceDbError(f"snapshot '{name}': items hash {actual[:12]} does not match the stored {sha[:12]} (edited or damaged).")
    return items, manifest if isinstance(manifest, dict) else json.loads(manifest)


# --- prices -----------------------------------------------------------------------

def price_cache_rows(cache_dir: str | Path) -> dict[str, list[tuple]]:
    """Every <cache_dir>/prices/<TICKER>.csv (+ .json), validated with the price validation. Ticker -> rows for PRICE_UPSERT."""
    cache = PriceCache(cache_dir)
    out: dict[str, list[tuple]] = {}
    for csv in sorted(cache.root.glob("*.csv")):
        ticker = csv.stem.upper()
        try:
            cached = cache.get(csv.stem)
            if cached is None:
                raise ValueError("no .json metadata next to the CSV")
            raw, meta = cached
            df = validate_history(raw, ticker)
            if meta.get("rows") != len(df):
                raise ValueError(f"{len(df)} rows in the CSV but the metadata says {meta.get('rows')}")
            fetched = datetime.fromisoformat(meta["fetched_utc"])
            out[ticker] = [(ticker, r.date, float(r.open), float(r.high), float(r.low), float(r.close),
                            None if pd.isna(r.volume) else int(r.volume), bool(r.is_anomaly), "psxdata", fetched)
                           for r in df.itertuples(index=False)]
        except (ValueError, KeyError, StructureChangedError) as exc:
            raise EvidenceDbError(f"price cache for {ticker} is not usable: {exc}") from None
    if not out:
        raise EvidenceDbError(f"no price CSV files in {cache.root}")
    return out


def _query(url: str, sql: str, params: tuple = ()) -> list[tuple]:
    if not url:
        raise EvidenceDbError("MIZAN_DATABASE_URL is not set")
    psycopg = _psycopg()
    try:
        with psycopg.connect(url, autocommit=True, connect_timeout=20) as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()
    except psycopg.Error as exc:
        raise EvidenceDbError(f"database error ({type(exc).__name__}, sqlstate {getattr(exc, 'sqlstate', None)}).") from None


def load_prices_to_db(cache_dir: str | Path, url: str) -> dict[str, tuple[int, date, date]]:
    """Upsert every cached price history in ONE transaction. Returns ticker -> (rows, first date, last date) as stored."""
    rows = price_cache_rows(cache_dir)      # everything is validated before a connection is opened
    psycopg = _psycopg()
    try:
        with psycopg.connect(url, autocommit=False, connect_timeout=20) as conn, conn.cursor() as cur:
            cur.execute(PRICE_DDL)
            for ticker_rows in rows.values():
                cur.executemany(PRICE_UPSERT, ticker_rows)
            cur.execute(f"SELECT ticker, count(*), min(date), max(date) FROM {SCHEMA}.prices GROUP BY ticker ORDER BY ticker")
            stored = {r[0]: (r[1], r[2], r[3]) for r in cur.fetchall()}
            conn.commit()
    except psycopg.Error as exc:
        raise EvidenceDbError(f"database error ({type(exc).__name__}, sqlstate {getattr(exc, 'sqlstate', None)}). Nothing was committed.") from None
    return stored


def price_history_from_db(url: str, ticker: str) -> pd.DataFrame:
    """One ticker's full history from evidence.prices (PRICE_COLUMNS, oldest first; empty if none). Used by build_snapshot --prices-from database."""
    rows = _query(url, f"SELECT date, open, high, low, close, volume, is_anomaly FROM {SCHEMA}.prices WHERE ticker = %s ORDER BY date",
                  (ticker.upper(),))
    df = pd.DataFrame(rows, columns=PRICE_COLUMNS)
    df["volume"] = df["volume"].astype("Int64")
    return df


_engines: dict[str, object] = {}
_engines_lock = threading.Lock()


def _engine(url: str):
    """One pooled SQLAlchemy engine per URL, created once. pool_pre_ping replaces a connection the server has dropped."""
    with _engines_lock:
        if url not in _engines:
            from sqlalchemy import create_engine
            driver_url = "postgresql+psycopg://" + url.split("://", 1)[-1]
            _engines[url] = create_engine(driver_url, pool_pre_ping=True, connect_args={"connect_timeout": 20})
        return _engines[url]


def _pooled_query(url: str, sql: str, params: tuple) -> list[tuple]:
    """Like _query, on a connection from the pool (returned to it, not closed)."""
    if not url:
        raise EvidenceDbError("MIZAN_DATABASE_URL is not set")
    psycopg = _psycopg()
    try:
        from sqlalchemy.exc import SQLAlchemyError
    except ImportError as exc:  # pragma: no cover
        raise EvidenceDbError("SQLAlchemy is not installed: pip install -r requirements.txt") from exc
    try:
        conn = _engine(url).raw_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        finally:
            conn.close()                # back to the pool
    except (psycopg.Error, SQLAlchemyError) as exc:
        raise EvidenceDbError(f"database error ({type(exc).__name__}).") from None   # the message could echo the URL


class DbPrices:
    """evidence.prices with each ticker's FULL history kept in memory for ttl_s seconds.

    Only whole histories are cached: the window and the as_of cap are applied to them on every request, so no result for one as_of can
    be served for another. A ticker without rows is not cached. An expired entry is read again; if that read fails, the error is raised
    (stale rows are not served).
    """

    def __init__(self, url: str, ttl_s: float = 3600.0, clock=time.monotonic):
        self.url, self.ttl_s, self._clock = url, ttl_s, clock
        self._cache: dict[str, tuple[float, pd.DataFrame]] = {}

    def _fetch(self, tickers: list[str]) -> dict[str, pd.DataFrame]:
        rows = _pooled_query(self.url, f"SELECT ticker, date, open, high, low, close, volume, is_anomaly FROM {SCHEMA}.prices "
                                       "WHERE ticker = ANY(%s) ORDER BY ticker, date", (tickers,))
        by_ticker: dict[str, list[tuple]] = {}
        for r in rows:
            by_ticker.setdefault(r[0], []).append(r[1:])
        now = self._clock()
        frames = {t: pd.DataFrame(r, columns=PRICE_COLUMNS) for t, r in by_ticker.items()}
        for ticker, frame in frames.items():
            self._cache[ticker] = (now, frame)
        return frames

    def warm(self, tickers) -> int:
        """Read every given ticker in one query. Returns how many had rows. Raises EvidenceDbError."""
        return len(self._fetch(sorted({t.upper() for t in tickers})))

    def has(self, ticker: str) -> bool:
        """Whether this ticker's history is in memory and younger than the TTL (so `rows` will not query). No query is made."""
        entry = self._cache.get(ticker.upper())
        return entry is not None and self._clock() - entry[0] < self.ttl_s

    def rows(self, ticker: str, start: date | None = None, end: date | None = None,
             as_of: date | None = None, default_days: int = 90) -> list[PriceRow]:
        """Like prices.cached_price_rows: same window, as_of cap and errors (CacheMiss, ValueError)."""
        ticker = ticker.upper()
        entry = self._cache.get(ticker)
        if entry is not None and self._clock() - entry[0] < self.ttl_s:
            frame = entry[1]
        else:
            frame = self._fetch([ticker]).get(ticker)
        if frame is None:
            raise CacheMiss(f"{ticker}: no prices in the database")
        return price_window(frame, start, end, as_of, default_days)


def latest_snapshot_name(url: str) -> str:
    """The newest snapshot (by created_utc) in the database."""
    rows = _query(url, f"SELECT name FROM {SCHEMA}.snapshots ORDER BY created_utc DESC NULLS LAST LIMIT 1")
    if not rows:
        raise EvidenceDbError("there is no snapshot in the database")
    return rows[0][0]
