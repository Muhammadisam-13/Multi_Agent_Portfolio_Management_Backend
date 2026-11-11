"""Price sources behind one small interface (decision D22).

    PriceSource.fetch_history(symbol, kind) -> raw full history, one request, no cache, no validation.

Everything else (live switch, throttle, validation, cache, fallback policy) lives once in `prices.PriceLoader` and
`prices.PriceService`, so the two sources get identical guarantees and can be compared fairly.

  PsxdataSource  the pinned `psxdata` package (HistoricalScraper). Its own Chrome-like User-Agent is replaced by the
                 project's, it never uses a proxy (trust_env off), and it skips psxdata's hidden ~/.psxdata cache.
  PsxDpsSource   our own small client for the same PSX page (POST /historical, HTML table) built on the copied
                 PoliteClient and DpsSession (X-Req-Id token exactly as the PSX page's own script sends it).

Both talk to dps.psx.com.pk. They are two implementations of one data feed, not two independent datasets.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import pandas as pd

from app.core.config import Settings
from app.data.fetch.client import PoliteClient, user_agent
from app.data.fetch.dps_session import BASE, DpsSession
from app.data.fetch.errors import (
    BlockedError,
    FetchError,
    ServerError,
    StructureChangedError,
)

PSXDATA_VERSION = "1.2.0"   # keep in step with requirements.txt (a test checks it)
HISTORICAL_PATH = "/historical"


@dataclass(frozen=True)
class SourceCapabilities:
    ohlc: bool
    volume: bool
    indices: bool            # can it return an index history (KSE100, sector indices)?  None-like "unknown" = False until checked
    adjusted: bool | None    # prices adjusted for bonus / dividends? None = not known


class PriceSource(Protocol):
    name: str
    capabilities: SourceCapabilities

    def source_url(self, symbol: str, kind: str = "stock") -> str: ...

    def fetch_history(self, symbol: str, kind: str = "stock") -> pd.DataFrame:
        """The symbol's whole history as the source returns it (any order). Raises FetchError subclasses."""


def _page_url(symbol: str, kind: str = "stock") -> str:
    """A page a person can open to see the data: the company page, or the portal root for an index."""
    return f"{BASE}/" if kind == "index" else f"{BASE}/company/{symbol}"


# --- psxdata ---------------------------------------------------------------------------

class PsxdataSource:
    name = "psxdata"
    capabilities = SourceCapabilities(ohlc=True, volume=True, indices=False, adjusted=None)

    def __init__(self, settings: Settings, scraper=None):
        self.settings = settings
        self._scraper = scraper

    def source_url(self, symbol: str, kind: str = "stock") -> str:
        return _page_url(symbol, kind)

    def _build_scraper(self):
        import psxdata
        import requests
        from psxdata.scrapers.historical import HistoricalScraper
        from psxdata.scrapers.token import TokenProvider

        if psxdata.__version__ != PSXDATA_VERSION:
            raise FetchError(f"psxdata {psxdata.__version__} is installed but {PSXDATA_VERSION} is pinned; "
                             f"run pip install -r requirements.txt")
        ua = user_agent(self.settings)
        token_session = requests.Session()
        token_session.trust_env = False            # never pick up HTTP(S)_PROXY from the environment
        token_session.headers.update({"User-Agent": ua})
        scraper = HistoricalScraper(token_provider=TokenProvider(session=token_session))   # never pass proxy=
        scraper._session.trust_env = False
        scraper._session.headers["User-Agent"] = ua      # psxdata's default is a Chrome string; ours names the project
        return scraper

    def fetch_history(self, symbol: str, kind: str = "stock") -> pd.DataFrame:
        from psxdata.exceptions import (
            PSXAuthError, PSXConnectionError, PSXParseError, PSXRateLimitError, PSXServerError,
        )
        if self._scraper is None:
            self._scraper = self._build_scraper()
        try:
            return self._scraper.fetch(symbol)
        except PSXAuthError as exc:
            raise BlockedError(
                f"{symbol}: PSX refused the psxdata request (401/403). PSX requires an X-Req-Id token on data requests "
                f"since 2026-09-24 and it was not accepted. Stopping; not retrying, no other source is tried. ({exc})") from exc
        except PSXRateLimitError as exc:
            raise BlockedError(f"{symbol}: PSX rate-limited the psxdata request (429). Stopping. ({exc})") from exc
        except (PSXConnectionError, PSXServerError) as exc:
            raise ServerError(f"{symbol}: psxdata could not reach PSX after its own retries. ({exc})") from exc
        except PSXParseError as exc:
            raise StructureChangedError(f"{symbol}: psxdata could not parse PSX's response. ({exc})") from exc


# --- direct PSX source ---------------------------------------------------------------

_DATE_FORMATS = ("%b %d, %Y", "%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y")
_HEADER_MAP = {"DATE": "date", "OPEN": "open", "HIGH": "high", "LOW": "low", "CLOSE": "close", "VOLUME": "volume"}


def _parse_date(text: str):
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _parse_number(text: str) -> float | None:
    cleaned = re.sub(r"[,\sA-Za-z%]", "", text or "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_history_table(html: str, symbol: str = "?") -> pd.DataFrame:
    """The first <table> of a /historical answer -> DataFrame(date, open, high, low, close, volume).

    Headers are read from the table, never assumed by position. Raises StructureChangedError if the expected columns
    are not there. Rows whose date cannot be read are dropped and counted in the error if none remain.
    """
    from bs4 import BeautifulSoup

    table = BeautifulSoup(html, "html.parser").find("table")
    if table is None:
        raise StructureChangedError(f"{symbol}: no table in the /historical answer")
    headers = [_HEADER_MAP.get(th.get_text(strip=True).upper(), th.get_text(strip=True).lower()) for th in table.find_all("th")]
    missing = [c for c in _HEADER_MAP.values() if c not in headers]
    if missing:
        raise StructureChangedError(f"{symbol}: /historical table lacks columns {missing} (has {headers})")
    body = table.find("tbody")
    rows = []
    for tr in (body.find_all("tr") if body else table.find_all("tr")):
        cells = [td.get_text(strip=True) for td in tr.find_all("td")]
        if len(cells) < len(headers):
            continue
        rec = dict(zip(headers, cells))
        d = _parse_date(rec["date"])
        if d is None:
            continue
        rows.append({"date": d, **{c: _parse_number(rec[c]) for c in ("open", "high", "low", "close", "volume")}})
    if not rows:
        raise StructureChangedError(f"{symbol}: /historical table has no readable rows")
    return pd.DataFrame(rows)


class PsxDpsSource:
    name = "psx_dps"
    capabilities = SourceCapabilities(ohlc=True, volume=True, indices=False, adjusted=None)

    def __init__(self, settings: Settings, client: PoliteClient | None = None, session: DpsSession | None = None):
        self.settings = settings
        self._client = client
        self._session = session

    def source_url(self, symbol: str, kind: str = "stock") -> str:
        return _page_url(symbol, kind)

    def fetch_history(self, symbol: str, kind: str = "stock") -> pd.DataFrame:
        if self._session is None:
            client = self._client or PoliteClient(self.settings)
            self._session = DpsSession(client, token_page=f"{BASE}/")
        html = self._session.post_form(HISTORICAL_PATH, {"symbol": symbol})
        return parse_history_table(html, symbol)


# --- factory ---------------------------------------------------------------------------

SOURCES = {"psxdata": PsxdataSource, "psx_dps": PsxDpsSource}


def make_sources(settings: Settings, live: bool | None = None) -> tuple[PriceSource, PriceSource]:
    """(primary, fallback) according to PRICE_SOURCE; the fallback is the other implementation."""
    primary_name = settings.price_source
    fallback_name = "psx_dps" if primary_name == "psxdata" else "psxdata"
    def build(name):
        if name == "psx_dps":
            return PsxDpsSource(settings, client=PoliteClient(settings, live=live))
        return PsxdataSource(settings)
    return build(primary_name), build(fallback_name)
