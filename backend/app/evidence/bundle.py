# Adapted from Multi_Agent_Portfolio_Management_Backend/mizan/retrieval/bundle.py (commit ac2b73f): `build_bundle(items, ticker, as_of)` filtered a list
# by ticker and date. Here the bundle is assembled from the evidence store with defaults (latest indicator, compact price context, window of
# announcements and cards, market context) and still built through our validated EvidenceBundle, which refuses later dates and other tickers.
"""Build the as-of evidence bundle for one ticker (Prompt 5).

Hard rules (CLAUDE.md), enforced again by `EvidenceBundle` itself:
  1. No look-ahead: only items dated on or before as_of. Cards, the daily summary and the price context are built FOR as_of (their expected
     moves come from calibration(as_of), their sources are cut at as_of), never taken from a store built later.
  2. Ticker isolation: the ticker's own items plus market-level (MACRO) items.

What a bundle holds (`docs/decisions.md` D33):
  * the latest indicator summary of the ticker (the latest value of its series, whatever its age);
  * the latest base-rate item of each horizon (1, 2 and 5 trading days; D34): how large the stock's moves have been over the last 250 trading days;
  * one compact price-context item over the last `price_days` trading days (closes only, built from the price items);
  * the ticker's announcements, filings and news of the last `window_days` calendar days;
  * market context: the newest value of every macro series (KSE-100, the ticker's sector index, USD/PKR with its age, the global series, each with
    the one-day lag it was dated with), the newest value of each GDELT tone series, and market news of the window;
  * signal cards of the ticker and market-level cards of the window, and the daily qualitative summary of the ticker as of `as_of` over the same window
    (so the top cards it names are cards of the bundle; a budget cut can still drop them: only ids shown in the rendered context are citable).
Items older than the window are dropped unless they are the latest value of a series.
"""

from datetime import date

from app.data.quant.baserate import HORIZONS, is_baserate, horizon_of
from app.data.tickers import load_universe
from app.evidence.store import EvidenceStore
from app.schemas import MACRO, EvidenceBundle, EvidenceItem
from app.signals.cards import card_to_item, summary_to_item

DEFAULT_WINDOW_DAYS = 30
DEFAULT_PRICE_DAYS = 20
MAX_OWN_CARDS = 60
MAX_MARKET_CARDS = 20

# Sector index of each universe sector (an assumption written in D33: the OGTI and BKTI names; the other sectors have no index).
SECTOR_INDEX = {"Oil & Gas Exploration Companies": "OGTI", "Oil & Gas Marketing Companies": "OGTI", "Commercial Banks": "BKTI"}
BENCHMARK_INDEX = "KSE100"
SECTOR_INDEX_CODES = {i.code for i in load_universe().indices if i.role == "sector"}


def price_context_item(store: EvidenceStore, ticker: str, as_of: date, days: int = DEFAULT_PRICE_DAYS) -> EvidenceItem | None:
    """One compact item over the last `days` trading days of the ticker's closes dated on or before as_of (None: no price yet)."""
    rows = [i for i in store.index.for_ticker(ticker, as_of) if i.kind == "price" and i.value is not None][-days:]
    if not rows:
        return None
    first, last = rows[0], rows[-1]
    hi = max(rows, key=lambda i: (i.value, i.date))
    lo = min(rows, key=lambda i: (i.value, -i.date.toordinal()))
    change = (last.value / first.value - 1) * 100 if first.value else 0.0
    n = len(rows)
    text = (f"{ticker} price context over the last {n} trading days ({first.date.isoformat()} to {last.date.isoformat()}), closes as printed by PSX: "
            f"close {last.value:.2f} PKR on {last.date.isoformat()}; change {change:+.2f}% from the close of {first.date.isoformat()} ({first.value:.2f} PKR); "
            f"highest close {hi.value:.2f} PKR on {hi.date.isoformat()}; lowest close {lo.value:.2f} PKR on {lo.date.isoformat()}. "
            f"Built by FaithfulTrader from the daily price items {first.id} to {last.id}.")
    return EvidenceItem(
        id=f"{ticker}-PXCTX-{last.date.isoformat()}-{days}D", ticker=ticker, source=f"computed from {last.source}", source_url=last.source_url,
        kind="price", date=last.date, text=text, value=last.value,
        values={"close": last.value, "first_close": first.value, "change_pct": round(change, 4), "high_close": hi.value, "low_close": lo.value,
                "trading_days": float(n)},
        details={"first_date": first.date.isoformat(), "last_date": last.date.isoformat(), "first_item": first.id, "last_item": last.id})


def market_context_items(store: EvidenceStore, ticker: str, as_of: date) -> list[EvidenceItem]:
    """The newest value of each macro series: KSE-100, the ticker's sector index, and every non-index series (USD/PKR, global series)."""
    info = load_universe().get(ticker)
    sector_code = SECTOR_INDEX.get(info.sector) if info else None
    out = []
    for item in store.macro_latest(as_of):
        key = item.id.split("-")[1]
        if key in SECTOR_INDEX_CODES and key != sector_code:
            continue
        out.append(item)
    return out


def build_bundle(store: EvidenceStore, ticker: str, as_of: date, window_days: int = DEFAULT_WINDOW_DAYS,
                 price_days: int = DEFAULT_PRICE_DAYS) -> EvidenceBundle:
    """The ticker's bundle as of `as_of` (see the module docstring). A ticker with no items of its own gives market-level items only."""
    ticker = ticker.strip().upper()
    if not ticker:
        raise ValueError("ticker must be non-empty")
    if type(as_of) is not date:
        raise TypeError(f"as_of must be datetime.date, got {type(as_of).__name__}")
    own = store.index.for_ticker(ticker, as_of)
    in_window = lambda i: (as_of - i.date).days <= window_days          # noqa: E731

    items: list[EvidenceItem] = []
    indicator = next((i for i in reversed(own) if i.kind == "indicator" and not is_baserate(i)), None)
    if indicator:
        items.append(indicator)
    for h in HORIZONS:
        base = next((i for i in reversed(own) if is_baserate(i) and horizon_of(i) == h), None)
        if base:
            items.append(base)
    ctx = price_context_item(store, ticker, as_of, price_days)
    if ctx:
        items.append(ctx)
    items += [i for i in own if i.kind not in ("indicator", "price") and in_window(i)]                   # announcements, filings, news, tone, ...
    items += market_context_items(store, ticker, as_of)
    tone: dict[str, EvidenceItem] = {}
    for i in store.index.for_ticker(MACRO, as_of):                                                       # oldest first, so the last of a series wins
        if i.kind == "tone":
            tone[i.id.split("-")[2]] = i
    items += [tone[k] for k in sorted(tone)]                                                             # the latest value of each tone series
    items += [i for i in store.index.for_ticker(MACRO, as_of) if i.kind in ("news", "flow", "announcement", "filing") and in_window(i)]
    if ticker in store.signals.tickers():
        items += [card_to_item(c) for c in store.signals.cards(ticker, as_of, limit=MAX_OWN_CARDS, lookback_days=window_days)]
        items.append(summary_to_item(store.signals.summary(ticker, as_of, window_days)))
    items += [card_to_item(c) for c in store.signals.cards(MACRO, as_of, limit=MAX_MARKET_CARDS, lookback_days=window_days)]

    unique: dict[str, EvidenceItem] = {}
    for item in items:
        if item.id in unique:
            raise ValueError(f"duplicate evidence id: {item.id}")
        unique[item.id] = item.visible_on(as_of)                   # later repeats of a merged event and post-fetch tags removed (final review)
    return EvidenceBundle(ticker=ticker, as_of=as_of, items=tuple(sorted(unique.values(), key=lambda i: (i.date, i.id))))
