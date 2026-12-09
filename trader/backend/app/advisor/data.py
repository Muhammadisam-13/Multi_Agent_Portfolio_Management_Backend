"""Advisor data access (advisor build plan B1, docs/advisor/advisor-data-map.md): the two universes, `can_debate`, `evidence_depth` and lot sizes.

* SCORING universe: tickers with at least SCORING_MIN_DAYS (250) trading days of prices dated on or before as_of. Scorecards (B2) are computed for
  these only. Prices come from `MarketData` (evidence.prices in database mode, the snapshot files otherwise) and are always cut at as_of here.
* DEBATE universe: the stocks of `app/data/universe.json` (25). Only these can be debated (the debate API refuses any other ticker), so only these
  may become a pick or a destination of a trade (B3 to B5).
* `evidence_depth(t, as_of)`: how much text the debate would have for t, from the snapshot items dated on or before as_of, t's own items only:
  full_text (at least one item with document text), titles_only (announcement titles, results rows, notices, headlines, but no document text),
  prices_only (nothing but prices and the items computed from them).
* Lot size: the repo has one value for all stocks, LOT_SIZE_PSX (default 1 share), marked TO CONFIRM (D38). It is reported as "assumed" in every
  output until a confirmed per-ticker value exists.

Nothing here fetches anything or calls a model. Every result says the date it is as of and where the prices came from.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Literal

import pandas as pd

from app.core.config import Settings
from app.data.tickers import Universe, load_universe
from app.portfolio.market import AsOfView, MarketData
from app.schemas import MACRO, EvidenceItem

Depth = Literal["full_text", "titles_only", "prices_only"]
LotStatus = Literal["confirmed", "assumed"]

# Mizan types whose items are passages of a document (always text).
MIZAN_FULL_TEXT_TYPES = {"report_section", "presentation_section"}
# What Mizan's announcements fetcher writes when the PDF text is included (mizan/fetcher/announcements.py); without it the item is the title only.
MIZAN_TEXT_MARKERS = ("Document text", "its opening reads:")
# Kinds that are prices or computed from prices, or market-wide: they never count as evidence depth.
NOT_DEPTH_KINDS = {"price", "indicator", "qual_score", "macro", "tone", "flow"}

LOT_NOTE = "LOT_SIZE_PSX setting (one value for every stock), TO CONFIRM against the PSX rules (D38); not checked per ticker"


def item_depth(item: EvidenceItem) -> Literal["full_text", "title"] | None:
    """full_text, title, or None (a price, a value computed from prices, or a market-wide item)."""
    if item.ticker == MACRO or item.kind in NOT_DEPTH_KINDS:
        return None
    details = item.details or {}
    mizan_type = details.get("mizan_type")
    if mizan_type is not None:                       # an item converted from a Mizan snapshot (app/bridge/mizan.py)
        if mizan_type in MIZAN_FULL_TEXT_TYPES:
            return "full_text"
        if mizan_type == "announcement" and any(m in item.text for m in MIZAN_TEXT_MARKERS):
            return "full_text"
        return "title"
    # our own snapshot: report and presentation passages are text (app/data/qual/reports.py); a "-none" report item says no passage was found.
    # Our announcements carry no document text (D29) and news items are a headline with a short snippet.
    if item.kind == "filing" and details.get("section") in ("report", "presentation") and not item.id.endswith("-none"):
        return "full_text"
    return "title"


@dataclass(frozen=True)
class EvidenceDepth:
    ticker: str
    as_of: date
    depth: Depth
    n_full_text: int                 # items with document text dated on or before as_of
    n_titles: int                    # title-only items (announcement titles, results rows, notices, headlines)
    newest_text_date: date | None    # newest non-price item, any depth
    snapshot: str


def evidence_depth(items: Iterable[EvidenceItem], ticker: str, as_of: date, snapshot: str = "") -> EvidenceDepth:
    """Depth from `items` (all the snapshot's, or just the ticker's): only the ticker's OWN items dated on or before as_of count (no MACRO)."""
    t = ticker.strip().upper()
    full = titles = 0
    newest: date | None = None
    for i in items:
        if i.ticker != t or i.date > as_of:
            continue
        kind = item_depth(i)
        if kind is None:
            continue
        full += kind == "full_text"
        titles += kind == "title"
        newest = i.date if newest is None or i.date > newest else newest
    depth: Depth = "full_text" if full else ("titles_only" if titles else "prices_only")
    return EvidenceDepth(t, as_of, depth, full, titles, newest, snapshot)


@dataclass(frozen=True)
class LotSize:
    ticker: str
    shares: int
    status: LotStatus
    note: str


def lot_size(ticker: str, settings: Settings) -> LotSize:
    """Shares per lot. The repo has no per-ticker value and the single default is unconfirmed, so the status is always "assumed" for now."""
    return LotSize(ticker.strip().upper(), settings.lot_size_psx, "assumed", LOT_NOTE)


@dataclass(frozen=True)
class Coverage:
    ticker: str
    days: int                        # trading days with a price, dated on or before as_of
    first: date | None
    last: date | None                # newest price on or before as_of (older than as_of = the stock did not trade on as_of or has stopped)


@dataclass(frozen=True)
class Universes:
    as_of: date
    min_days: int
    price_source: str                # MarketData.name: "evidence.prices to <date>" or the snapshot's name
    scoring: tuple[str, ...]
    debate: tuple[str, ...]
    coverage: dict[str, Coverage]
    excluded: dict[str, str] = field(default_factory=dict)    # ticker -> why it is not in the scoring universe

    @property
    def scoring_not_debatable(self) -> tuple[str, ...]:
        """Scored, so they can be ranked and shown, but never picked or traded into (no debate is possible)."""
        return tuple(t for t in self.scoring if t not in self.debate)

    @property
    def debate_not_scored(self) -> tuple[str, ...]:
        return tuple(t for t in self.debate if t not in self.scoring)


def debate_universe(universe: Universe | None = None) -> tuple[str, ...]:
    return tuple(sorted((universe or load_universe()).tickers()))


def can_debate(ticker: str, universe: Universe | None = None) -> bool:
    """Whether the debate (and so the faithfulness layer) can run on this stock: it must be in universe.json."""
    return (universe or load_universe()).get(ticker) is not None


def coverage_of(frame: pd.DataFrame | None, ticker: str, as_of: date) -> Coverage:
    if frame is None or not len(frame):
        return Coverage(ticker, 0, None, None)
    dates = frame["date"][frame["date"] <= as_of]
    return Coverage(ticker, int(len(dates)), dates.min() if len(dates) else None, dates.max() if len(dates) else None)


def scoring_universe(frames: dict[str, pd.DataFrame], as_of: date, min_days: int) -> tuple[tuple[str, ...], dict[str, Coverage], dict[str, str]]:
    """(scoring tickers, coverage per ticker, excluded ticker -> reason) from full frames; only rows dated on or before as_of are counted."""
    coverage = {t: coverage_of(f, t, as_of) for t, f in frames.items()}
    scoring, excluded = [], {}
    for t in sorted(coverage):
        c = coverage[t]
        if c.days >= min_days:
            scoring.append(t)
        else:
            excluded[t] = f"{c.days} trading days of prices on or before {as_of.isoformat()}; at least {min_days} needed"
    return tuple(scoring), coverage, excluded


class AdvisorData:
    """What the advisor reads: prices (MarketData), the snapshot's items (for depth) and universe.json. Every read is cut at as_of."""

    def __init__(self, market: MarketData, items: Iterable[EvidenceItem], settings: Settings, snapshot: str = "",
                 universe: Universe | None = None, candidates: Iterable[str] | None = None):
        self.market, self.settings, self.snapshot = market, settings, snapshot
        self.universe = universe or load_universe()
        self._by_ticker: dict[str, list[EvidenceItem]] = {}
        for i in items:
            self._by_ticker.setdefault(i.ticker, []).append(i)
        # Candidates for scoring: the given list (the Mizan snapshot's tickers in database mode), else every ticker with prices.
        self.candidates = tuple(sorted({c.strip().upper() for c in candidates})) if candidates is not None else tuple(market.tickers())
        self._books: dict[date, object] = {}     # as_of -> ScoreBook (B2), kept in memory for the life of this object
        self._views: dict[date, AsOfView] = {}   # as_of -> AsOfView (D48 P5): indicators and breaks computed once per ticker
        self._lock = threading.RLock()            # D49: the warm-up thread and a request never build two books or views for one as_of

    @classmethod
    def from_store(cls, market: MarketData, store, settings: Settings, universe: Universe | None = None) -> "AdvisorData":
        """From an EvidenceStore: its tickers (MACRO left out) are the scoring candidates when it has any."""
        tickers = store.index.tickers() - {MACRO}
        return cls(market, store.index, settings, store.snapshot_name, universe, tickers or None)

    def prices(self, ticker: str, as_of: date) -> pd.DataFrame | None:
        """One ticker's daily rows dated on or before as_of (a copy), oldest first; None when there are none."""
        f = self.market.frames.get(ticker.strip().upper())
        if f is None:
            return None
        cut = f[f["date"] <= as_of].reset_index(drop=True).copy()
        return cut if len(cut) else None

    def universes(self, as_of: date) -> Universes:
        frames = {t: self.market.frames.get(t) for t in self.candidates}
        frames = {t: (f[f["date"] <= as_of] if f is not None else None) for t, f in frames.items()}
        scoring, coverage, excluded = scoring_universe(frames, as_of, self.settings.scoring_min_days)
        return Universes(as_of, self.settings.scoring_min_days, self.market.name, scoring, debate_universe(self.universe), coverage, excluded)

    def can_debate(self, ticker: str) -> bool:
        return can_debate(ticker, self.universe)

    def scorebook(self, as_of: date):
        """The B2 scorecards of every scoring-universe stock at as_of (app/advisor/scorecard.py), computed once per as_of and kept in memory here.
        Takes no risk level or goal: those only weight and filter the book (scorecard.scorecard, scorecard.rank)."""
        from app.advisor.scorecard import build_scorebook

        with self._lock:
            if as_of not in self._books:
                frames = {t: self.market.frames.get(t) for t in self.candidates}
                self._books[as_of] = build_scorebook(frames, as_of, self.settings, self.market.name)
            return self._books[as_of]

    def as_of_view(self, as_of: date) -> AsOfView:
        """The prices cut at as_of as one `AsOfView`, made once per as_of and kept in memory here (like the scorebook). Its indicators,
        bonus / split breaks and the screens built on them are then computed once per ticker for every plan, level and goal at that as_of
        (D48 P5). The view refuses any row dated after as_of, and its frames are copies, so nothing outside can change them."""
        with self._lock:
            if as_of not in self._views:
                self._views[as_of] = self.market.as_of(as_of)
            return self._views[as_of]

    def warm(self, as_of: date) -> dict:
        """D49: compute, ahead of the first request, what the first starter plan at as_of would compute: the scorebook and, for every stock of
        the scoring universe, the as_of view's indicators and breaks (`AsOfView.state`, about 86 % of a first call's time on 10-year histories).
        Returns what was done and how long it took; reads nothing but the prices already in memory."""
        started = time.perf_counter()
        book = self.scorebook(as_of)
        t_book = time.perf_counter() - started
        view = self.as_of_view(as_of)
        for t in book.universe:
            view.state(t, self.settings.history_lookback_days)
        return {"as_of": as_of.isoformat(), "stocks": len(book.universe), "scorebook_s": round(t_book, 3),
                "seconds": round(time.perf_counter() - started, 3), "price_source": self.market.name}

    def evidence_depth(self, ticker: str, as_of: date) -> EvidenceDepth:
        t = ticker.strip().upper()
        return evidence_depth(self._by_ticker.get(t, ()), t, as_of, self.snapshot)

    def lot_size(self, ticker: str) -> LotSize:
        return lot_size(ticker, self.settings)

    def facts(self, ticker: str, as_of: date) -> dict:
        """Everything B1 knows about one ticker, as plain data with its date and sources (for the later advisor outputs and the docs)."""
        t = ticker.strip().upper()
        f = self.market.frames.get(t)
        cov = coverage_of(f[f["date"] <= as_of] if f is not None else None, t, as_of)
        lot = self.lot_size(t)
        d = self.evidence_depth(t, as_of)
        return {"ticker": t, "as_of": as_of.isoformat(), "price_source": self.market.name, "price_days": cov.days,
                "first_price": cov.first.isoformat() if cov.first else None, "last_price": cov.last.isoformat() if cov.last else None,
                "scored": cov.days >= self.settings.scoring_min_days, "can_debate": self.can_debate(t),
                "evidence_depth": d.depth, "full_text_items": d.n_full_text, "title_items": d.n_titles, "evidence_snapshot": self.snapshot,
                "lot_size": lot.shares, "lot_size_status": lot.status, "lot_size_note": lot.note}
