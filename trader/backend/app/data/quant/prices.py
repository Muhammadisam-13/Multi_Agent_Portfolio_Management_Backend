# Adapted from Multi_Agent_Portfolio_Management_Backend/mizan/data/prices.py (commit ac2b73f): PriceLoader, PriceCache,
# validate_history, prices_to_items and the cache reader come from there. Changes: the loader no longer calls psxdata
# itself but any PriceSource (app/data/quant/sources.py); FetchConfig -> Settings; cache is per source; items are the
# Pydantic EvidenceItem (kind "price", market "PSX", source_url, value = close); is_anomaly is computed here for every
# source; rows of an unfinished trading day are dropped; staleness is reported; a refusal never triggers the fallback.
"""Price histories: validation, per-source on-disk cache, one loader with a fallback policy, evidence items.

Rules that every source gets (so sources are interchangeable and comparable):
  - live calls only when live fetching is on; tests, the API and cache-only builds never touch the network;
  - each symbol's full history is fetched once and cached under data/cache/prices/<source>/ (git-ignored);
    it is fetched again only on request (refresh) or when live and the cache lacks days we need and is older than
    FETCH_MAX_AGE_HOURS;
  - live calls are spaced by one shared Throttle;
  - every fetch is validated before it is cached;
  - a refusal (BlockedError) stops the run. It is NEVER answered by switching to the other source, because both sources
    talk to the same PSX host: that would be working around the refusal (decision D22).
"""

import json
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

from app.core.config import Settings
from app.data.fetch.client import Throttle
from app.data.fetch.errors import (
    BlockedError,
    CacheMiss,
    FetchError,
    LiveFetchDisabled,
    StructureChangedError,
)
from app.data.quant.calendar import PKT, pkt_today
from app.data.quant.corporate_actions import find_events
from app.data.quant.limits import PriceLimitSchedule, limits_for
from app.data.quant.sources import PriceSource
from app.schemas import EvidenceItem

PRICE_COLUMNS = ["date", "open", "high", "low", "close", "volume", "is_anomaly"]
EARLIEST_PLAUSIBLE = date(1990, 1, 1)
STALE_AFTER_DAYS = 10            # newest row older than this many days before today: reported as stale (e.g. delisted)
PSX_FINAL_AFTER = time(17, 0)    # Pakistan time; the session closes about 15:30, rows are final after this


@dataclass(frozen=True)
class PriceHistory:
    symbol: str
    df: pd.DataFrame          # oldest first, PRICE_COLUMNS, date as datetime.date
    source: str               # the source that supplied the rows (stamped on the items)
    source_url: str
    fetched_utc: datetime
    from_cache: bool
    warnings: tuple[str, ...] = ()


# --- validation (pure) -----------------------------------------------------------

def validate_history(df: pd.DataFrame, symbol: str, kind: str = "stock", now: datetime | None = None) -> tuple[pd.DataFrame, list[str]]:
    """Check a full history; return (frame sorted oldest first, warnings). Raises StructureChangedError.

    Indices need only date and close. Stocks need date, open, high, low, close, volume. `is_anomaly` is recomputed here
    (OHLC inconsistent or negative volume) so every source is judged the same way. A row dated today (Pakistan time)
    fetched before PSX_FINAL_AFTER is dropped: it may be an intraday price, not a close.
    """
    now = now or datetime.now(timezone.utc)
    today = pkt_today(now)
    needed = ["date", "close"] if kind == "index" else ["date", "open", "high", "low", "close", "volume"]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise StructureChangedError(f"{symbol}: price result is missing columns {missing}")
    if df.empty:
        raise StructureChangedError(f"{symbol}: no price rows (unknown or delisted symbol?)")

    df = df.copy()
    for col in ("open", "high", "low", "volume"):
        if col not in df.columns:
            df[col] = float("nan")
    df["date"] = pd.to_datetime(df["date"]).dt.date
    for col in ("open", "high", "low", "close"):
        df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").astype(float)
    df = df.dropna(subset=["close"]).sort_values("date").reset_index(drop=True)
    if df.empty:
        raise StructureChangedError(f"{symbol}: no row has a close price")
    warnings: list[str] = []
    if df["date"].duplicated().any():
        # identical repeats are harmless; two different rows for one date cannot be resolved without guessing
        value_cols = ["open", "high", "low", "close", "volume"]
        conflicting = df[df["date"].duplicated(keep=False)].drop_duplicates(subset=["date"] + value_cols)["date"].duplicated().any()
        if conflicting:
            raise StructureChangedError(f"{symbol}: duplicate trading dates with different values in price result")
        n = int(df["date"].duplicated().sum())
        df = df.drop_duplicates(subset=["date"] + value_cols).reset_index(drop=True)
        warnings.append(f"{symbol}: dropped {n} identical duplicate row(s)")
    if df["date"].min() < EARLIEST_PLAUSIBLE or df["date"].max() > today:
        raise StructureChangedError(f"{symbol}: implausible date range {df['date'].min()}..{df['date'].max()} (today is {today})")
    if (df["close"] <= 0).any():
        raise StructureChangedError(f"{symbol}: non-positive close price")

    if df["date"].max() == today and now.astimezone(PKT).time() < PSX_FINAL_AFTER:
        df = df[df["date"] < today].reset_index(drop=True)
        warnings.append(f"{symbol}: dropped the row dated {today}, fetched before {PSX_FINAL_AFTER:%H:%M} Pakistan time (may be intraday)")
        if df.empty:
            raise StructureChangedError(f"{symbol}: only today's unfinished row was returned")

    bad = (df["low"] > df["open"]) | (df["low"] > df["close"]) | (df["open"] > df["high"]) | (df["close"] > df["high"]) | (df["volume"] < 0)
    df["is_anomaly"] = bad.fillna(False).astype(bool) | (df["is_anomaly"].astype(bool) if "is_anomaly" in df.columns else False)
    stale_days = (today - df["date"].max()).days
    if stale_days > STALE_AFTER_DAYS:
        warnings.append(f"{symbol}: STALE, newest row is {df['date'].max()} ({stale_days} days before {today})")
    return df[PRICE_COLUMNS], warnings


def slice_prices(df: pd.DataFrame, start: date | None = None, end: date | None = None) -> pd.DataFrame:
    out = df
    if start is not None:
        out = out[out["date"] >= start]
    if end is not None:
        out = out[out["date"] <= end]
    return out.reset_index(drop=True)


# --- items (pure) ----------------------------------------------------------------

def prices_to_items(symbol: str, df: pd.DataFrame, source: str, source_url: str | None, start: date | None = None,
                    end: date | None = None, limit_pct: float = 10.0, tolerance_pct: float = 1.0,
                    schedule: PriceLimitSchedule | None = None, residual_pct: float = 5.0) -> list[EvidenceItem]:
    """One price item per trading day in [start, end], dated that day, from the full history `df`.

    `close` and `value` are always the close PSX printed. The daily change uses the previous row's close, which is earlier
    data, so no item depends on anything after its own date. A close-to-close move beyond the day's price limit is a
    suspected bonus/split (corporate_actions.py): if a clean ratio explains it the change shown is the adjusted one and
    the item says "adjusted by inferred factor"; otherwise the raw move is shown and labelled as not a return. Cash
    dividends are never adjusted.
    """
    symbol = symbol.upper()
    limits = limits_for(df["date"], limit_pct, schedule)
    events = {e.index: e for e in find_events(df, limits, tolerance_pct, residual_pct)}
    items = []
    prev_close = None
    for i, row in enumerate(df.itertuples(index=False)):
        if (start is None or row.date >= start) and (end is None or row.date <= end):
            change = ""
            ev = events.get(i)
            if prev_close:
                pct = (row.close - prev_close) / prev_close * 100
                if ev is not None and ev.matched:
                    change = (f", {ev.residual_pct:+.2f}% vs previous close {prev_close:.2f} after adjusting it by inferred "
                              f"factor {ev.factor:g} ({pct:+.2f}% as printed)")
                else:
                    change = f", {pct:+.2f}% vs previous close {prev_close:.2f}"
            vol = f"volume {int(row.volume):,} shares" if pd.notna(row.volume) else "volume not reported"
            notes = ""
            if row.is_anomaly:
                notes += " Row flagged as a data anomaly (inconsistent open/high/low/close or negative volume)."
            if ev is not None:
                lim = f"{ev.limit_pct:g}%"
                if ev.matched:
                    notes += (f" Suspected bonus or split: the move is beyond the {lim} daily price limit and matches a clean ratio, so "
                              f"earlier prices are adjusted by inferred factor {ev.factor:g} (divided by it, volumes multiplied) in the "
                              f"indicators; the close shown is the raw printed close.")
                else:
                    notes += (f" Suspected unadjusted corporate action (bonus or split): the move is beyond the {lim} daily price limit, "
                              f"so it is not treated as a return, and indicator windows crossing it are excluded ({ev.reason}).")
                if schedule is not None and row.date < schedule.first_start:
                    notes += (f" The price limit before {schedule.first_start.isoformat()} is not in the configured schedule; "
                              f"the earliest configured value was used.")
            items.append(EvidenceItem(
                id=f"{symbol}-PRICE-{row.date.isoformat()}", ticker=symbol, source=source, source_url=source_url,
                kind="price", date=row.date, value=float(row.close),
                text=(f"{symbol} on {row.date.isoformat()}: open {row.open:.2f}, high {row.high:.2f}, low {row.low:.2f}, "
                      f"close {row.close:.2f} PKR{change}; {vol}. Source: {source}, prices as printed by PSX "
                      f"(not adjusted for bonus issues, splits or cash dividends).{notes}"),
            ))
        prev_close = row.close
    return items


# --- cache -----------------------------------------------------------------------

class PriceCache:
    """data/cache/prices/<source>/<SYMBOL>.csv plus .json (source, url, fetch time, row count, range, warnings)."""

    def __init__(self, root: Path, source: str):
        self.root = Path(root) / "prices" / source

    def get(self, symbol: str) -> tuple[pd.DataFrame, dict] | None:
        csv, meta = self.root / f"{symbol}.csv", self.root / f"{symbol}.json"
        if not csv.exists() or not meta.exists():
            return None
        df = pd.read_csv(csv)
        df["date"] = pd.to_datetime(df["date"]).dt.date
        df["is_anomaly"] = df["is_anomaly"].astype(bool)
        return df[PRICE_COLUMNS], json.loads(meta.read_text(encoding="utf-8"))

    def reject(self, symbol: str, raw: pd.DataFrame, when: datetime) -> Path:
        """Write a response that failed validation to rejected/ (git-ignored cache) for diagnosis. Never read back."""
        folder = self.root / "rejected"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{symbol}-{when.strftime('%Y%m%dT%H%M%SZ')}.csv"
        raw.to_csv(path, index=False)
        return path

    def put(self, symbol: str, df: pd.DataFrame, meta: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        df.to_csv(self.root / f"{symbol}.csv", index=False)
        (self.root / f"{symbol}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


# --- the loader (one source) ---------------------------------------------------------

class PriceLoader:
    """Owns the live switch, the throttle, validation and the cache for ONE PriceSource."""

    def __init__(self, settings: Settings, source: PriceSource, live: bool | None = None,
                 throttle: Throttle | None = None, cache_dir: Path | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.settings = settings
        self.source = source
        self.live = settings.live_fetch if live is None else live
        self.throttle = throttle or Throttle(settings.fetch_min_interval_s)
        self.cache = PriceCache(cache_dir or settings.data_dir / "cache", source.name)
        self._now = now

    def load_history(self, symbol: str, kind: str = "stock", refresh: bool = False,
                     needed_until: date | None = None) -> PriceHistory:
        symbol = symbol.upper()
        cached = self.cache.get(symbol)
        if cached is not None and not refresh and not self._stale_for(cached, needed_until):
            df, meta = cached
            return self._history(symbol, df, meta, from_cache=True)

        if not self.live:
            if refresh:
                raise LiveFetchDisabled(f"{symbol}: refresh asked for but live fetching is off")
            raise CacheMiss(f"{symbol}: no cached prices from {self.source.name} and live fetching is off (use --live once)")

        self.throttle.wait()
        fetched = self._now()
        raw = self.source.fetch_history(symbol, kind)
        try:
            df, warnings = validate_history(raw, symbol, kind, now=fetched)
        except StructureChangedError:
            self.cache.reject(symbol, raw, fetched)       # keep what we received, so the problem can be looked at
            raise
        if cached is not None and len(df) < len(cached[0]):
            raise StructureChangedError(f"{symbol}: refreshed history has {len(df)} rows, fewer than the {len(cached[0])} cached; keeping the cached copy")
        meta = {
            "symbol": symbol, "kind": kind, "source": self.source.name, "source_url": self.source.source_url(symbol, kind),
            "fetched_utc": fetched.isoformat(timespec="seconds"), "rows": len(df),
            "date_range": [df["date"].min().isoformat(), df["date"].max().isoformat()], "warnings": warnings,
        }
        self.cache.put(symbol, df, meta)
        return self._history(symbol, df, meta, from_cache=False)

    def _stale_for(self, cached, needed_until: date | None) -> bool:
        """Live, the cache lacks days we need, and it is older than FETCH_MAX_AGE_HOURS."""
        if not self.live or needed_until is None:
            return False
        df, meta = cached
        age = self._now() - datetime.fromisoformat(meta["fetched_utc"])
        return df["date"].max() < needed_until and age > timedelta(hours=self.settings.fetch_max_age_hours)

    def _history(self, symbol: str, df: pd.DataFrame, meta: dict, from_cache: bool) -> PriceHistory:
        return PriceHistory(symbol, df, meta.get("source", self.source.name), meta.get("source_url", ""),
                            datetime.fromisoformat(meta["fetched_utc"]), from_cache, tuple(meta.get("warnings", [])))


# --- primary + fallback --------------------------------------------------------------

class PriceService:
    """Primary loader, fallback loader, and the policy between them.

    - primary works: use it.
    - BlockedError: raised at once. The fallback is NOT tried (same host: that would work around the refusal).
    - CacheMiss / LiveFetchDisabled (live is off): the fallback's cache is read, never a live call.
    - ServerError, FetchTimeout, StructureChangedError, NotFoundError: the fallback is tried; the result carries a
      warning naming the primary's error.
    """

    def __init__(self, primary: PriceLoader, fallback: PriceLoader | None = None):
        self.primary, self.fallback = primary, fallback

    def load_history(self, symbol: str, kind: str = "stock", refresh: bool = False,
                     needed_until: date | None = None) -> PriceHistory:
        try:
            return self.primary.load_history(symbol, kind, refresh, needed_until)
        except BlockedError:
            raise
        except FetchError as exc:
            if self.fallback is None:
                raise
            try:
                h = self.fallback.load_history(symbol, kind, refresh, needed_until)
            except BlockedError:
                raise
            except FetchError as exc2:
                raise type(exc)(f"{exc} | fallback {self.fallback.source.name}: {type(exc2).__name__}: {exc2}") from exc2
            note = f"{symbol}: primary source {self.primary.source.name} failed ({type(exc).__name__}: {exc}); used {h.source}"
            return PriceHistory(h.symbol, h.df, h.source, h.source_url, h.fetched_utc, h.from_cache, h.warnings + (note,))


def make_price_service(settings: Settings, live: bool | None = None, throttle: Throttle | None = None) -> PriceService:
    """PRICE_SOURCE is the primary, the other implementation the fallback; one shared throttle between them."""
    from app.data.quant.sources import make_sources

    live = settings.live_fetch if live is None else live
    throttle = throttle or Throttle(settings.fetch_min_interval_s)
    primary, fallback = make_sources(settings, live)
    return PriceService(PriceLoader(settings, primary, live, throttle), PriceLoader(settings, fallback, live, throttle))
