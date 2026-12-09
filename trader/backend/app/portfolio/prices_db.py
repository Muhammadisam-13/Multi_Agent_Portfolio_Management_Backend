"""Daily prices for the portfolio builder and the advisor from the central database (`evidence.prices`, Mizan D23), advisor build plan B1.

Used only when the settings already point at the database: EVIDENCE_SOURCE=mizan, MIZAN_EVIDENCE_SOURCE=database and MIZAN_DATABASE_URL set
(the reader URL is enough). Otherwise the builder reads the trader's own snapshot files as before, and tests stay on files.

The rows come through Mizan's own `DbPrices` (mizan/data/evidence_db.py): each ticker's FULL history is held in memory for
MIZAN_PRICE_CACHE_TTL_S seconds and the as_of cap is applied on every read, so a result for one as_of is never served for another.
Nothing here prints or logs the URL; database errors become `PriceDbError` with Mizan's URL-free message.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Callable, Iterable

import pandas as pd

from app.bridge.mizan import ensure_mizan_importable, uses_database
from app.core.config import Settings

SOURCE = "evidence.prices (central database, Mizan D23)"
FRAME_COLUMNS = ["date", "open", "high", "low", "close", "volume", "is_anomaly"]


class PriceDbError(RuntimeError):
    """The database could not be read; the message never contains the URL."""


def prices_from_database(settings: Settings) -> bool:
    """Whether the builder's prices come from evidence.prices (the existing database settings), not from snapshot files."""
    return settings.evidence_source == "mizan" and uses_database(settings) and bool(settings.mizan_database_url.strip())


class DbPriceFrames:
    """Full daily price frames per ticker from evidence.prices, oldest first, through Mizan's memory cache."""

    def __init__(self, url: str, ttl_s: float = 3600.0, mizan_root=None, clock: Callable[[], float] = time.monotonic):
        if mizan_root is not None:
            ensure_mizan_importable(mizan_root)
        from mizan.data.evidence_db import DbPrices
        self._db = DbPrices(url, ttl_s, clock)
        self.ttl_s, self._clock = ttl_s, clock
        self._warmed: dict[str, float] = {}          # ticker -> when it was last read in a batch (absent tickers too, so they are not re-read per call)

    @classmethod
    def from_settings(cls, settings: Settings, clock: Callable[[], float] = time.monotonic) -> "DbPriceFrames":
        return cls(settings.mizan_database_url, settings.mizan_price_cache_ttl_s, settings.mizan_root, clock)

    def _warm(self, tickers: list[str]) -> None:
        """One query for every requested ticker whose batch read is missing or older than the TTL."""
        from mizan.data.evidence_db import EvidenceDbError
        now = self._clock()
        stale = [t for t in tickers if t not in self._warmed or now - self._warmed[t] >= self.ttl_s]
        if not stale:
            return
        try:
            self._db.warm(stale)
        except EvidenceDbError as exc:
            raise PriceDbError(f"evidence.prices could not be read: {exc}") from None
        for t in stale:
            self._warmed[t] = now

    def frames(self, tickers: Iterable[str], as_of: date | None = None) -> dict[str, pd.DataFrame]:
        """ticker -> full history (FRAME_COLUMNS), cut at as_of when given (no row dated after it). Tickers without rows are left out."""
        from mizan.data.evidence_db import EvidenceDbError
        from mizan.data.prices import EARLIEST_PLAUSIBLE
        from mizan.fetcher.errors import CacheMiss
        wanted = sorted({t.strip().upper() for t in tickers if t and t.strip()})
        self._warm(wanted)
        out: dict[str, pd.DataFrame] = {}
        for t in wanted:
            if not self._db.has(t):       # the batch read found no rows for it (rows() would query again for nothing)
                continue
            try:
                rows = self._db.rows(t, start=EARLIEST_PLAUSIBLE, as_of=as_of)
            except CacheMiss:
                continue
            except EvidenceDbError as exc:
                raise PriceDbError(f"evidence.prices could not be read for {t}: {exc}") from None
            except ValueError:            # as_of before the first row: nothing to show
                continue
            if rows:
                out[t] = pd.DataFrame([(r.date, r.open, r.high, r.low, r.close, r.volume, r.is_anomaly) for r in rows], columns=FRAME_COLUMNS)
        return out
