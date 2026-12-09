"""Price data for the portfolio builder, the paper portfolio and the outcome tracker, with the look-ahead rule built into the access paths (D38).

Two ways in, on purpose:
  * `MarketData.as_of(d)` gives an `AsOfView`: every frame is CUT at d when the view is made (rows dated after d are not copied), so the suggestion
    builder, which only ever receives a view, cannot read a later price even by mistake. Indicators, breaks (bonus / split detection and its
    adjustment) and correlations are computed on the cut frames only, because a later split would back-adjust earlier prices.
  * `MarketData.bars_after(ticker, d, n)` and `frame_through(ticker, last)`: for the paper portfolio and the outcome tracker, which need what happened
    AFTER a suggestion's date. They take an explicit date and never fall back to a weekday calendar: a day that is not in the data does not exist.
Prices are the raw closes PSX printed (the reference price of a suggestion is the last raw close).
"""

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from app.core.config import Settings
from app.data.quant.corporate_actions import find_events
from app.data.quant.indicators import IndicatorParams, compute_indicators
from app.data.quant.limits import PriceLimitSchedule, limits_for
from app.evidence.reader import SnapshotReader

COLUMNS = ["date", "open", "high", "low", "close", "volume"]


class MarketDataError(ValueError):
    """The data cannot answer the request (no price on the date, not enough later days); the message says why."""


def params_of(settings: Settings) -> IndicatorParams:
    return IndicatorParams(limit_pct=settings.price_limit_pct, near_fraction=settings.price_limit_near_fraction,
                           jump_tolerance_pct=settings.jump_tolerance_pct, limit_schedule=PriceLimitSchedule(settings.price_limit_schedule),
                           adjust_residual_pct=settings.adjust_residual_pct)


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise MarketDataError(f"price frame is missing columns {missing}")
    out = df[COLUMNS].copy()
    out["date"] = [d if isinstance(d, date) else pd.Timestamp(d).date() for d in out["date"]]
    out = out.dropna(subset=["open", "high", "low", "close"]).sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    for c in ("open", "high", "low", "close", "volume"):
        out[c] = out[c].astype(float)
    return out


@dataclass(frozen=True)
class Bar:
    date: date
    open: float
    high: float
    low: float
    close: float


class MarketData:
    """Full daily price frames per ticker (oldest first). `name` is the snapshot they come from (cited on every number)."""

    def __init__(self, frames: dict[str, pd.DataFrame], name: str, settings: Settings, item_ids: set[str] | None = None):
        self.frames = {t.upper(): _clean(f) for t, f in frames.items()}
        self.name = name
        self.settings = settings
        self.params = params_of(settings)
        self.item_ids = item_ids                 # ids of the snapshot's evidence items (None: unknown, nothing is checked)

    @classmethod
    def from_reader(cls, reader: SnapshotReader, tickers: list[str], settings: Settings) -> "MarketData":
        frames = {}
        for t in tickers:
            df = reader.prices(t)
            if df is not None and len(df):
                frames[t] = df
        return cls(frames, reader.name, settings, {i.id for i in reader.items})

    @classmethod
    def from_database(cls, source, tickers: list[str], settings: Settings, item_ids: set[str] | None = None) -> "MarketData":
        """Prices of any tickers from evidence.prices (`source` is an `app.portfolio.prices_db.DbPriceFrames`), advisor build plan B1.

        The name records the newest date read ("evidence.prices to 2026-12-08"): the table is append-only (Mizan's updater never changes a stored
        row), so prices up to that date are reproducible. `item_ids` are the ids of the evidence store the debates read (IND / BASERATE ids are cited
        only if it holds them)."""
        frames = source.frames(tickers)
        if not frames:
            raise MarketDataError("evidence.prices has no rows for any of the requested tickers")
        latest = max(f["date"].iloc[-1] for f in frames.values())
        return cls(frames, f"evidence.prices to {latest.isoformat()}", settings, item_ids)

    def has_day(self, d: date) -> bool:
        """Whether any stock has a price on d (else d is not a trading day in this data)."""
        return any((f["date"] == d).any() for f in self.frames.values())

    def tickers(self) -> list[str]:
        return sorted(self.frames)

    def latest_date(self) -> date | None:
        lasts = [f["date"].iloc[-1] for f in self.frames.values() if len(f)]
        return max(lasts) if lasts else None

    def as_of(self, as_of: date) -> "AsOfView":
        return AsOfView({t: f[f["date"] <= as_of].reset_index(drop=True).copy() for t, f in self.frames.items()}, as_of, self.name, self.settings)

    # --- after a date (paper portfolio, outcome tracker only) ---------------------------
    def frame_through(self, ticker: str, last: date) -> pd.DataFrame:
        f = self.frames.get(ticker.upper())
        if f is None:
            raise MarketDataError(f"no prices for {ticker} in snapshot {self.name}")
        return f[f["date"] <= last].reset_index(drop=True).copy()

    def bars_after(self, ticker: str, d: date, n: int | None = None) -> list[Bar]:
        """The first n rows dated strictly after d (all of them when n is None); only days that exist in the data."""
        f = self.frames.get(ticker.upper())
        if f is None:
            raise MarketDataError(f"no prices for {ticker} in snapshot {self.name}")
        later = f[f["date"] > d]
        if n is not None:
            later = later.head(n)
        return [Bar(r.date, r.open, r.high, r.low, r.close) for r in later.itertuples(index=False)]

    def last_date_of(self, ticker: str) -> date | None:
        f = self.frames.get(ticker.upper())
        return f["date"].iloc[-1] if f is not None and len(f) else None


@dataclass(frozen=True)
class TickerState:
    """What is known about one ticker at the close of as_of (from the cut frame)."""

    ticker: str
    last_date: date | None
    close: float | None
    atr_14: float | None
    atr_14_pct: float | None
    vol_20d: float | None
    median_value_20: float | None
    limit_proximity: float | None
    limit_pct: float
    breaks_in_window: tuple[str, ...]          # labels of suspected bonus / split breaks inside the look-back window

    @property
    def fresh(self) -> bool:
        """A price on the as_of date itself (else the stock did not trade that day or the data stops earlier)."""
        return self.close is not None


class AsOfView:
    """Frames cut at as_of. Everything the suggestion builder knows about prices comes from here."""

    def __init__(self, frames: dict[str, pd.DataFrame], as_of: date, name: str, settings: Settings):
        for t, f in frames.items():
            if len(f) and f["date"].iloc[-1] > as_of:
                raise AssertionError(f"look-ahead: the {t} frame of the view for {as_of} holds {f['date'].iloc[-1]}")
        self.frames, self.as_of, self.name, self.settings = frames, as_of, name, settings
        self.params = params_of(settings)
        self._ind: dict[str, pd.DataFrame] = {}
        self._breaks: dict[str, list] = {}

    def frame(self, ticker: str) -> pd.DataFrame | None:
        return self.frames.get(ticker.upper())

    def indicators(self, ticker: str) -> pd.DataFrame | None:
        t = ticker.upper()
        if t not in self._ind:
            f = self.frames.get(t)
            self._ind[t] = compute_indicators(f, None, self.params) if f is not None and len(f) else None
        return self._ind[t]

    def breaks(self, ticker: str) -> list:
        """Suspected bonus / split breaks found on the CUT frame (row index = first row after the break)."""
        t = ticker.upper()
        if t not in self._breaks:
            f = self.frames.get(t)
            if f is None or not len(f):
                self._breaks[t] = []
            else:
                lim = limits_for(f["date"], self.params.limit_pct, self.params.limit_schedule)
                self._breaks[t] = find_events(f, lim, self.params.jump_tolerance_pct, self.params.adjust_residual_pct)
        return self._breaks[t]

    def state(self, ticker: str, lookback: int) -> TickerState:
        t = ticker.upper()
        f = self.frames.get(t)
        limit_pct = self.params.limit_schedule.at(self.as_of)[0] if self.params.limit_schedule else self.params.limit_pct
        if f is None or not len(f) or f["date"].iloc[-1] != self.as_of:
            last = f["date"].iloc[-1] if f is not None and len(f) else None
            return TickerState(t, last, None, None, None, None, None, None, limit_pct, ())
        ind = self.indicators(t).iloc[-1]
        lo = max(0, len(f) - lookback)
        brk = tuple(e.label for e in self.breaks(t) if e.index > lo)

        def num(x) -> float | None:
            return None if x is None or (isinstance(x, float) and np.isnan(x)) else float(x)

        return TickerState(t, self.as_of, float(f["close"].iloc[-1]), num(ind.get("atr_14")), num(ind.get("atr_14_pct")), num(ind.get("vol_20d")),
                           num(ind.get("median_value_20")), num(ind.get("limit_proximity")), limit_pct, brk)

    def stale_date(self, ticker: str) -> date | None:
        f = self.frames.get(ticker.upper())
        return f["date"].iloc[-1] if f is not None and len(f) else None

    def daily_returns(self, tickers: list[str], lookback: int) -> pd.DataFrame:
        """Joint daily close-to-close returns (in fractions) of the tickers, on the dates all of them traded, the last `lookback` rows up to as_of.
        A day on which ANY of them has a suspected bonus / split break is dropped for all (a printed -50 % split day is not a return)."""
        tickers = sorted({t.upper() for t in tickers})
        cols, bad = {}, set()
        for t in tickers:
            f = self.frames.get(t)
            if f is None or len(f) < 2:
                continue
            s = pd.Series(f["close"].to_numpy(), index=list(f["date"]))
            cols[t] = s.pct_change()
            for e in self.breaks(t):
                bad.add(e.date)
        if not cols:
            return pd.DataFrame()
        joint = pd.DataFrame(cols).dropna(how="any")
        joint = joint[[d not in bad for d in joint.index]]
        return joint.sort_index().tail(lookback)
