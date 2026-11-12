"""Helpers for the qualitative-source tests: a fake polite client that serves the hand-written fixtures and counts every call."""

from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from app.data.fetch.dps_session import TOKEN_PAGE
from app.data.fetch.errors import FetchError, NotFoundError
from app.data.qual.psx_results import URL as RESULTS_URL
from app.data.quant.calendar import TradingCalendar

FIX = Path(__file__).parent / "fixtures" / "qual"
FEED_URL = "https://www.dawn.com/feeds/business"
NOW = datetime(2026, 11, 12, 7, 0, tzinfo=timezone.utc)          # 12:00 in Pakistan, Thursday
START, END = date(2026, 10, 13), date(2026, 11, 12)
TOKEN_HTML = '<html><script>window.__ps = {"_k": "abcdefghijklmnopqrstuvwx"};</script></html>'


def read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def calendar() -> TradingCalendar:
    """Business days 2026-09-01 to 2026-11-30 (no holidays), enough for the one-day rules."""
    return TradingCalendar(list(pd.bdate_range("2026-09-01", "2026-11-30").date))


class FakeQualClient:
    """Stands in for PoliteClient: answers from the fixtures, raises what `errors` says for a URL part, records every call.

    errors: {substring of the URL: exception instance}. `live` mirrors PoliteClient.live.
    """

    def __init__(self, errors: dict[str, Exception] | None = None, live: bool = True, symbol_errors: dict[str, Exception] | None = None):
        self.errors = errors or {}
        self.symbol_errors = symbol_errors or {}             # {ticker: exception} for the announcements list request of that ticker
        self.live = live
        self.calls: list[tuple[str, str, str]] = []             # (method, url, symbol or "")

    def _check(self, method: str, url: str, symbol: str = "") -> None:
        self.calls.append((method, url, symbol))
        for part, exc in self.errors.items():
            if part in url:
                raise exc

    def calls_to(self, part: str) -> int:
        return sum(part in url for _, url, _ in self.calls)

    def get_text(self, url, headers=None, params=None, timeout=None):
        self._check("GET", url)
        if url == TOKEN_PAGE:
            return TOKEN_HTML
        if url == RESULTS_URL:
            return read("results_page.html")
        if "/company/" in url:
            sym = url.rsplit("/", 1)[1]
            if sym == "OGDC":
                return read("company_OGDC.html")
            raise NotFoundError(f"HTTP 404 from {url}")
        if url == FEED_URL:
            return read("dawn_feed.xml")
        if "gdeltproject.org/api" in url:
            return read("gdelt_volume.json" if "timelinevolraw" in url else "gdelt_tone.json")
        raise NotFoundError(f"HTTP 404 from {url} (not served by this fake)")

    def post_text(self, url, data, headers=None):
        sym = data.get("symbol", "")
        self._check("POST", url, sym)
        if sym in self.symbol_errors:
            raise self.symbol_errors[sym]
        if url.endswith("/announcements") and sym in ("OGDC", "HBL"):
            return read(f"announcements_{sym}.html")
        raise NotFoundError(f"HTTP 404 from {url} for {sym}")

    def get_bytes(self, url, headers=None):
        self._check("GET", url)
        raise FetchError("no documents in this fake")
