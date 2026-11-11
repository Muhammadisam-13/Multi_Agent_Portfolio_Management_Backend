"""Market and global context as items of kind "macro" with ticker MACRO.

AS-OF RULES (decision D23). `as_of = D` means after the PSX close on D, Pakistan time.
  - PSX series (KSE-100 and sector indices): value for day D is dated D.
  - US and other overseas series: a value for day D is only known after the PSX session of D is over, so its item date
    is the next PSX trading day after D (TradingCalendar.next_trading_day_after). A Friday value is dated Monday, or
    Tuesday if Monday is a PSX holiday.
  - Series that are published late (FRED's weekly Brent and broad dollar index) wait longer: the item date is the next
    trading day after D + `extra_lag_days`. The lags are configured, conservative and NOT verified against FRED's
    release calendar. Revised values are not tracked: we hold the value as fetched, on its first possible date.
  - SBP USD/PKR: we have not verified when SBP publishes relative to the PSX close, so the value for D is dated
    D + USDPKR_LAG_TRADING_DAYS trading days (default 1, the safe direction).

Every source is optional. A source that is down, disabled, not configured or refused yields no items and an entry in
`MacroResult.availability` that says why; the others still work. FRED is off by default because its terms forbid caching
its data (D24). yfinance (EEM, FM) is off by default and allowed to fail.
"""

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

from app.core.config import Settings
from app.data.fetch.cache import PageCache, load_cached
from app.data.fetch.client import PoliteClient
from app.data.fetch.errors import FetchError, StructureChangedError
from app.data.quant.calendar import TradingCalendar
from app.schemas import MACRO, EvidenceItem

FRANKFURTER_SBP_URL = "https://api.frankfurter.dev/v2/providers/sbp/rates"
FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
STALE_AFTER_DAYS = 7           # a series whose newest observation is older than this before the window end is reported


@dataclass(frozen=True)
class MacroSeries:
    key: str                 # used in ids: MACRO-<KEY>-<observation date>
    label: str
    unit: str
    provider: str            # "sbp" | "fred" | "yfinance"
    code: str                # FRED series id, yfinance ticker, or "USD/PKR"
    source: str              # shown on items
    source_url: str
    extra_lag_days: int = 0  # calendar days added to the observation date before "next trading day after"


FRED_SERIES = (
    MacroSeries("BRENT", "Brent crude oil spot price", "USD per barrel", "fred", "DCOILBRENTEU", "FRED (EIA) DCOILBRENTEU",
                "https://fred.stlouisfed.org/series/DCOILBRENTEU", extra_lag_days=9),
    MacroSeries("VIX", "CBOE Volatility Index (VIX), close", "index points", "fred", "VIXCLS", "FRED (CBOE) VIXCLS",
                "https://fred.stlouisfed.org/series/VIXCLS"),
    MacroSeries("USD_BROAD", "Broad US dollar index (nominal)", "index", "fred", "DTWEXBGS", "FRED (Federal Reserve) DTWEXBGS",
                "https://fred.stlouisfed.org/series/DTWEXBGS", extra_lag_days=7),
    MacroSeries("US10Y", "US 10-year Treasury yield", "percent", "fred", "DGS10", "FRED (Federal Reserve) DGS10",
                "https://fred.stlouisfed.org/series/DGS10"),
)
USDPKR = MacroSeries("USDPKR", "USD/PKR exchange rate (SBP, daily average of banks' floating rates)", "PKR per USD", "sbp",
                     "USD/PKR", "Frankfurter API, provider SBP", "https://frankfurter.dev/providers/sbp/")
YF_SERIES = (
    MacroSeries("EEM", "iShares MSCI Emerging Markets ETF (EEM), close", "USD", "yfinance", "EEM", "Yahoo Finance via yfinance (EEM)",
                "https://finance.yahoo.com/quote/EEM"),
    MacroSeries("FM", "iShares MSCI Frontier and Select EM ETF (FM), close", "USD", "yfinance", "FM", "Yahoo Finance via yfinance (FM)",
                "https://finance.yahoo.com/quote/FM"),
)


@dataclass
class SeriesStatus:
    available: bool
    message: str = ""
    items: int = 0


@dataclass
class MacroResult:
    items: list[EvidenceItem] = field(default_factory=list)
    availability: dict[str, SeriesStatus] = field(default_factory=dict)

    def unavailable(self) -> dict[str, str]:
        return {k: v.message for k, v in self.availability.items() if not v.available}


# --- as-of rule (pure) ----------------------------------------------------------------

def item_date(series: MacroSeries, obs: date, calendar: TradingCalendar, settings: Settings) -> date:
    if series.provider == "sbp":
        return calendar.advance(obs, settings.usdpkr_lag_trading_days)
    return calendar.next_trading_day_after(obs + timedelta(days=series.extra_lag_days))


def observations_to_items(series: MacroSeries, obs: list[tuple[date, float]], calendar: TradingCalendar, settings: Settings,
                          start: date | None = None, end: date | None = None) -> list[EvidenceItem]:
    by_obs: dict[date, float] = dict(obs)
    items = []
    for d in sorted(by_obs):
        when = item_date(series, d, calendar, settings)
        if (start is not None and when < start) or (end is not None and when > end):
            continue
        lag_note = (f"Dated {when.isoformat()}, the first PSX session that could have known it"
                    + (f" (published with a delay, {series.extra_lag_days} days allowed)" if series.extra_lag_days else "") + ".")
        items.append(EvidenceItem(
            id=f"{MACRO}-{series.key}-{d.isoformat()}", ticker=MACRO, source=series.source, source_url=series.source_url,
            kind="macro", date=when, value=float(by_obs[d]),
            text=f"{series.label} on {d.isoformat()}: {by_obs[d]:g} {series.unit}. Source: {series.source}. {lag_note}"))
    return items


def index_items(code: str, name: str, df: pd.DataFrame, source: str, source_url: str | None,
                start: date | None, end: date | None) -> list[EvidenceItem]:
    """PSX index closes, dated the day they happened (no lag)."""
    items, prev = [], None
    for row in df.sort_values("date").itertuples(index=False):
        if (start is None or row.date >= start) and (end is None or row.date <= end):
            chg = f", {(row.close / prev - 1) * 100:+.2f}% vs previous close {prev:,.2f}" if prev else ""
            items.append(EvidenceItem(
                id=f"{MACRO}-{code}-{row.date.isoformat()}", ticker=MACRO, source=source, source_url=source_url, kind="macro",
                date=row.date, value=float(row.close),
                text=f"{name} ({code}) close on {row.date.isoformat()}: {row.close:,.2f} points{chg}. Source: {source}."))
        prev = row.close
    return items


# --- parsers (pure) -------------------------------------------------------------------

def parse_frankfurter(text: str) -> list[tuple[date, float]]:
    """Array of {date, base, quote, rate} -> USD/PKR observations. Raises StructureChangedError."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise StructureChangedError(f"Frankfurter answer is not JSON: {exc}") from exc
    if not isinstance(data, list):
        raise StructureChangedError("Frankfurter answer is not a list of rates")
    out = []
    for rec in data:
        if not isinstance(rec, dict) or not {"date", "base", "quote", "rate"} <= set(rec):
            raise StructureChangedError(f"Frankfurter record without date/base/quote/rate: {str(rec)[:80]}")
        if rec["base"] == "USD" and rec["quote"] == "PKR" and isinstance(rec["rate"], (int, float)) and rec["rate"] > 0:
            out.append((date.fromisoformat(rec["date"]), float(rec["rate"])))
    if not out:
        raise StructureChangedError("Frankfurter answer holds no USD/PKR rates")
    return out


def parse_fred(text: str) -> list[tuple[date, float]]:
    """FRED observations JSON -> (date, value); missing values (".") are skipped. Raises StructureChangedError."""
    try:
        data = json.loads(text)
        rows = data["observations"]
    except (ValueError, KeyError, TypeError) as exc:
        raise StructureChangedError(f"FRED answer has no 'observations': {exc!r}") from exc
    out = []
    for rec in rows:
        try:
            out.append((date.fromisoformat(rec["date"]), float(rec["value"])))
        except (ValueError, KeyError, TypeError):
            continue                      # "." means no value that day
    if not out:
        raise StructureChangedError("FRED answer holds no usable observations")
    return out


# --- the loader -----------------------------------------------------------------------

class MacroLoader:
    """Loads every configured macro source independently; one failing never blocks the rest."""

    def __init__(self, settings: Settings, client: PoliteClient, calendar: TradingCalendar, cache_dir: Path | None = None,
                 live: bool | None = None, yfinance_fetch: Callable[[str, date, date], list[tuple[date, float]]] | None = None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.settings, self.client, self.calendar = settings, client, calendar
        self.live = settings.live_fetch if live is None else live
        self.cache = PageCache((cache_dir or settings.data_dir / "cache") / "macro", suffix=".json")
        self._yf = yfinance_fetch or _yfinance_fetch
        self._now = now

    def load(self, start: date, end: date) -> MacroResult:
        result = MacroResult()
        fetch_from = start - timedelta(days=30)
        self._run(result, USDPKR, lambda: self._cached("usdpkr", FRANKFURTER_SBP_URL,
                  lambda: self.client.get_text(FRANKFURTER_SBP_URL, params={"base": "USD", "quotes": "PKR", "from": fetch_from.isoformat(), "to": end.isoformat()}),
                  parse_frankfurter, fetch_from), start, end)
        key = self.settings.fred_api_key.get_secret_value() if self.settings.fred_api_key else ""
        for s in FRED_SERIES:
            if not self.settings.fred_enabled:
                result.availability[s.key] = SeriesStatus(False, "FRED is switched off (FRED_ENABLED=false): its terms forbid caching its data, see D24")
            elif not key:
                result.availability[s.key] = SeriesStatus(False, "FRED_API_KEY is not set")
            else:
                self._run(result, s, lambda s=s: self._cached(
                    f"fred_{s.code}", FRED_URL,
                    lambda s=s: self.client.get_text(FRED_URL, params={"series_id": s.code, "api_key": key, "file_type": "json", "observation_start": fetch_from.isoformat()}),
                    parse_fred, fetch_from), start, end)
        for s in YF_SERIES:
            if not self.settings.yfinance_enabled:
                result.availability[s.key] = SeriesStatus(False, "yfinance is switched off (YFINANCE_ENABLED=false)")
            else:
                self._run(result, s, lambda s=s: self._yf(s.code, fetch_from, end), start, end)
        return result

    def _cached(self, namespace: str, url: str, fetch: Callable[[], str], parse, fetch_from: date) -> list[tuple[date, float]]:
        page, warning = load_cached(namespace, url, self.settings, self.live, self.cache, fetch, parse, now=self._now())
        obs = parse(page.text)
        self._warning = warning
        if obs and min(d for d, _ in obs) > fetch_from + timedelta(days=10):
            self._warning = (warning or "") + f" cached copy starts {min(d for d, _ in obs)}, later than the {fetch_from} asked for"
        return obs

    def _run(self, result: MacroResult, series: MacroSeries, get: Callable[[], list[tuple[date, float]]], start: date, end: date) -> None:
        self._warning = None
        try:
            obs = get()
            items = observations_to_items(series, obs, self.calendar, self.settings, start, end)
        except FetchError as exc:
            result.availability[series.key] = SeriesStatus(False, f"{type(exc).__name__}: {exc}")
            return
        except Exception as exc:        # optional sources (yfinance) are allowed to fail in any way
            result.availability[series.key] = SeriesStatus(False, f"{type(exc).__name__}: {exc}")
            return
        result.items += items
        msg = (self._warning or "").strip()
        newest = max(d for d, _ in obs)
        if (end - newest).days > STALE_AFTER_DAYS:
            msg = f"{msg} STALE: newest observation is {newest}, {(end - newest).days} days before {end}".strip()
        result.availability[series.key] = SeriesStatus(True, msg, len(items))


def _yfinance_fetch(symbol: str, start: date, end: date) -> list[tuple[date, float]]:
    import yfinance as yf     # optional dependency, not in requirements.txt

    hist = yf.Ticker(symbol).history(start=start.isoformat(), end=(end + timedelta(days=1)).isoformat())
    if hist.empty:
        raise StructureChangedError(f"yfinance returned nothing for {symbol}")
    return [(i.date(), float(c)) for i, c in zip(hist.index, hist["Close"])]
