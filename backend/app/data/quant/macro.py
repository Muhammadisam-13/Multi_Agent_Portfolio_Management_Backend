"""Market and global context as items of kind "macro" with ticker MACRO.

SOURCES (decision D27, terms read 2026-11-11, see docs/data-sources.md): US Treasury daily par yield curve (10 Yr), EIA
Europe Brent spot price (keyless xls file), Federal Reserve H.10 nominal broad dollar index (daily table), SBP USD/PKR through
Frankfurter. FRED is no longer used (its terms forbid caching, D24) and Cboe's VIX file is NOT used (Cboe's terms forbid
storing it without written permission). yfinance (EEM, FM) stays optional and off.

AS-OF RULES (decision D23). `as_of = D` means after the PSX close on D, Pakistan time.
  - PSX series (KSE-100 and sector indices): value for day D is dated D.
  - US daily series (Treasury yield): a value for day D is only known after the PSX session of D is over, so its item date is
    the next PSX trading day after D. A Friday value is dated Monday, or Tuesday if Monday is a PSX holiday.
  - EIA Brent: published with a delay. The workbook we read (2026-11-03 data, "Release Date 11/4/2026, Next Release Date
    11/12/2026") suggests releases a week or so apart, so the item date is the next trading day after D + 9 calendar days
    (`extra_lag_days`). That schedule is read from one file, not verified.
  - Federal Reserve H.10: published on Mondays at 4:15 p.m. US time for the previous business week (the release page says so;
    a federal holiday moves it to the next business day). The value for D is dated the next PSX trading day after
    (the first Monday after D) + 1 day, which also covers a holiday Monday.
  - SBP USD/PKR: we have not verified when SBP publishes relative to the PSX close, so the value for D is dated
    D + USDPKR_LAG_TRADING_DAYS trading days (default 1, the safe direction).
Revised values are not tracked: we hold the value as fetched, on its first possible date.

Every item says how old the observation was when it became visible (`values["age_days_at_item_date"]`); how old the newest
value is on a given as_of is reported by the API (`/market/context`, `series`).

Every source is optional. A source that is down, disabled, refused or skipped yields no items and an entry in
`MacroResult.availability` that says why; the others still work.
"""

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

from app.core.config import Settings
from app.data.fetch.cache import PageCache, load_cached
from app.data.fetch.client import PoliteClient
from app.data.fetch.errors import StructureChangedError
from app.data.quant.calendar import TradingCalendar
from app.schemas import MACRO, EvidenceItem

FRANKFURTER_SBP_URL = "https://api.frankfurter.dev/v2/providers/sbp/rates"
TREASURY_CSV_URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{year}/all"
                    "?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv")
TREASURY_PAGE_URL = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve"
EIA_BRENT_XLS_URL = "https://www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls"
EIA_BRENT_PAGE_URL = "https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s=RBRTE&f=D"
FED_BROAD_URL = "https://www.federalreserve.gov/releases/h10/summary/jrxwtfb_nb.htm"
STALE_AFTER_DAYS = 7           # a series whose newest observation is older than this before the window end is reported
FED_HOLIDAY_ALLOWANCE_DAYS = 1  # H.10 comes out on Monday, or the next business day after a federal holiday

SKIPPED = {
    "VIX": ("not used: Cboe's terms (cboe.com/terms section 2, cboe.com/global-disclaimers, read 2026-11-11) forbid storing its "
            "content or index values in a retrieval system without prior written permission, and we cache and freeze everything"),
}


@dataclass(frozen=True)
class MacroSeries:
    key: str                 # used in ids: MACRO-<KEY>-<observation date>
    label: str
    unit: str
    provider: str            # "sbp" | "treasury" | "eia" | "fed" | "yfinance"
    code: str                # column / series name, yfinance ticker, or "USD/PKR"
    source: str              # shown on items
    source_url: str
    extra_lag_days: int = 0  # calendar days added to the observation date before "next trading day after"


US10Y = MacroSeries("US10Y", "US 10-year Treasury par yield", "percent", "treasury", "10 Yr",
                    "US Treasury, Daily Treasury Par Yield Curve Rates (10 Yr)", TREASURY_PAGE_URL)
BRENT = MacroSeries("BRENT", "Brent crude oil spot price (Europe, FOB)", "USD per barrel", "eia", "RBRTE",
                    "US Energy Information Administration (EIA), Europe Brent Spot Price FOB (RBRTE)", EIA_BRENT_PAGE_URL, extra_lag_days=9)
USD_BROAD = MacroSeries("USD_BROAD", "Nominal broad US dollar index", "index", "fed", "jrxwtfb_nb",
                        "Federal Reserve Board, H.10 Nominal Broad Dollar Index (daily)", FED_BROAD_URL)
GLOBAL_SERIES = (US10Y, BRENT, USD_BROAD)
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

def next_monday_after(d: date) -> date:
    """The first Monday strictly after d."""
    return d + timedelta(days=7 - d.weekday())


def item_date(series: MacroSeries, obs: date, calendar: TradingCalendar, settings: Settings) -> date:
    if series.provider == "sbp":
        return calendar.advance(obs, settings.usdpkr_lag_trading_days)
    if series.provider == "fed":
        return calendar.next_trading_day_after(next_monday_after(obs) + timedelta(days=FED_HOLIDAY_ALLOWANCE_DAYS))
    return calendar.next_trading_day_after(obs + timedelta(days=series.extra_lag_days))


def observation_date(item_id: str) -> date:
    """MACRO-<KEY>-<YYYY-MM-DD> -> the observation date."""
    return date.fromisoformat(item_id.split("-", 2)[2])


def observations_to_items(series: MacroSeries, obs: list[tuple[date, float]], calendar: TradingCalendar, settings: Settings,
                          start: date | None = None, end: date | None = None) -> list[EvidenceItem]:
    by_obs: dict[date, float] = dict(obs)
    items = []
    for d in sorted(by_obs):
        when = item_date(series, d, calendar, settings)
        if (start is not None and when < start) or (end is not None and when > end):
            continue
        age = (when - d).days
        lag_note = (f"Observation date {d.isoformat()}; visible from {when.isoformat()}, the first PSX session that could have known it "
                    f"(age at that date: {age} calendar days"
                    + (f"; published with a delay, {series.extra_lag_days} days allowed" if series.extra_lag_days else "") + ").")
        items.append(EvidenceItem(
            id=f"{MACRO}-{series.key}-{d.isoformat()}", ticker=MACRO, source=series.source, source_url=series.source_url,
            kind="macro", date=when, value=float(by_obs[d]), values={"age_days_at_item_date": float(age)},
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


def parse_treasury_csv(text: str, column: str = "10 Yr") -> list[tuple[date, float]]:
    """Treasury daily par yield curve CSV (header Date,"1 Mo",...,"10 Yr",...; dates MM/DD/YYYY; "N/A" = no value)."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or "Date" not in rows[0] or column not in rows[0]:
        raise StructureChangedError(f"Treasury CSV has no 'Date' and '{column}' columns (header: {rows[0][:6] if rows else 'empty'})")
    di, ci = rows[0].index("Date"), rows[0].index(column)
    out = []
    for r in rows[1:]:
        if len(r) <= max(di, ci):
            continue
        try:
            out.append((datetime.strptime(r[di].strip(), "%m/%d/%Y").date(), float(r[ci])))
        except ValueError:
            continue                                  # "N/A" or an unreadable row
    if not out:
        raise StructureChangedError(f"Treasury CSV holds no usable '{column}' values")
    return out


_FED_DATE = re.compile(r"^\d{1,2}-[A-Za-z]{3}-\d{2}$")


def parse_fed_h10(text: str) -> list[tuple[date, float]]:
    """Fed H.10 daily table page: rows of 'D-MON-YY' and a number; 'ND' (no data, e.g. holidays) is skipped."""
    from bs4 import BeautifulSoup

    out = []
    for tr in BeautifulSoup(text, "lxml").find_all("tr"):
        cells = [c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
        if len(cells) >= 2 and _FED_DATE.match(cells[0]):
            try:
                out.append((datetime.strptime(cells[0].title(), "%d-%b-%y").date(), float(cells[1])))
            except ValueError:
                continue                              # "ND"
    if not out:
        raise StructureChangedError("Fed H.10 page holds no 'D-MON-YY' rows with values")
    return out


def parse_eia_xls(content: bytes) -> list[tuple[date, float]]:
    """EIA 'hist_xls' workbook: sheet 'Data 1', header rows then (Excel date, value). xlrd reads .xls (BSD licence)."""
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=content)
        sheet = book.sheet_by_name("Data 1")
    except Exception as exc:
        raise StructureChangedError(f"EIA workbook cannot be read or has no sheet 'Data 1': {exc}") from exc
    out = []
    for r in range(sheet.nrows):
        if sheet.ncols >= 2 and sheet.cell_type(r, 0) == xlrd.XL_CELL_DATE and sheet.cell_type(r, 1) == xlrd.XL_CELL_NUMBER:
            out.append((xlrd.xldate_as_datetime(sheet.cell_value(r, 0), book.datemode).date(), float(sheet.cell_value(r, 1))))
    if not out:
        raise StructureChangedError("EIA workbook holds no (date, value) rows")
    return out


def observations_to_csv(obs: list[tuple[date, float]]) -> str:
    """The normalised text we cache for sources whose raw file is binary: 'date,value' lines."""
    return "date,value\n" + "".join(f"{d.isoformat()},{v!r}\n" for d, v in sorted(obs))


def parse_observations_csv(text: str) -> list[tuple[date, float]]:
    rows = [r.split(",") for r in text.strip().splitlines()[1:]]
    out = [(date.fromisoformat(a), float(b)) for a, b in rows if a and b]
    if not out:
        raise StructureChangedError("cached observations hold no rows")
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
        self._warnings: list[str] = []

    def load(self, start: date, end: date) -> MacroResult:
        result = MacroResult()
        fetch_from = start - timedelta(days=30)
        self._run(result, USDPKR, lambda: self._cached(
            f"usdpkr_{fetch_from.isoformat()}_{end.isoformat()}", FRANKFURTER_SBP_URL,     # the answer depends on the range asked for
            lambda: self.client.get_text(FRANKFURTER_SBP_URL, params={"base": "USD", "quotes": "PKR", "from": fetch_from.isoformat(), "to": end.isoformat()}),
            parse_frankfurter), fetch_from, start, end)
        self._run(result, US10Y, lambda: self._treasury(fetch_from, end), fetch_from, start, end)
        self._run(result, BRENT, lambda: self._cached(
            "eia_brent", EIA_BRENT_XLS_URL,
            lambda: observations_to_csv(parse_eia_xls(self.client.get_bytes(EIA_BRENT_XLS_URL))),
            parse_observations_csv), fetch_from, start, end)
        self._run(result, USD_BROAD, lambda: self._cached(
            "fed_h10_broad", FED_BROAD_URL, lambda: self.client.get_text(FED_BROAD_URL), parse_fed_h10), fetch_from, start, end)
        for key, why in SKIPPED.items():
            result.availability[key] = SeriesStatus(False, why)
        if self.settings.fred_enabled:
            result.availability["FRED"] = SeriesStatus(False, "FRED_ENABLED=true has no effect: the FRED client was removed (D27); "
                                                              "its terms forbid caching")
        for s in YF_SERIES:
            if not self.settings.yfinance_enabled:
                result.availability[s.key] = SeriesStatus(False, "yfinance is switched off (YFINANCE_ENABLED=false)")
            else:
                self._run(result, s, lambda s=s: self._yf(s.code, fetch_from, end), fetch_from, start, end)
        return result

    def _treasury(self, fetch_from: date, end: date) -> list[tuple[date, float]]:
        obs: list[tuple[date, float]] = []
        for year in range(fetch_from.year, end.year + 1):      # one file per calendar year
            url = TREASURY_CSV_URL.format(year=year)
            obs += self._cached(f"treasury_{year}", url, lambda url=url: self.client.get_text(url), parse_treasury_csv)
        return obs

    def _cached(self, namespace: str, url: str, fetch: Callable[[], str], parse) -> list[tuple[date, float]]:
        """The cache holds the text `fetch` returns (raw for text sources, normalised 'date,value' for the binary EIA file)."""
        page, warning = load_cached(namespace, url, self.settings, self.live, self.cache, fetch, parse, now=self._now())
        if warning:
            self._warnings.append(warning)
        return parse(page.text)

    def _run(self, result: MacroResult, series: MacroSeries, get: Callable[[], list[tuple[date, float]]],
             fetch_from: date, start: date, end: date) -> None:
        self._warnings = []
        try:
            obs = get()
            items = observations_to_items(series, obs, self.calendar, self.settings, start, end)
        except Exception as exc:        # a source can fail in any way (FetchError, or an unreadable file); the others still run
            kind = type(exc).__name__
            result.availability[series.key] = SeriesStatus(False, f"{kind}: {exc}")
            return
        result.items += items
        if obs and min(d for d, _ in obs) > fetch_from + timedelta(days=10):
            self._warnings.append(f"data starts {min(d for d, _ in obs)}, later than the {fetch_from} asked for")
        msg = " ".join(self._warnings).strip()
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
