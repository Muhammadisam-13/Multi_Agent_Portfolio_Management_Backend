# Copied from Multi_Agent_Portfolio_Management_Backend/mizan/fetcher/client.py (commit ac2b73f), adapted:
# requests -> httpx (httpx.TimeoutException, httpx.HTTPError), FetchConfig -> app.core.config.Settings,
# `params` support and a per-request `timeout` added (D29), project User-Agent built from Settings (CONTACT_EMAIL only if set).
"""Polite HTTP client: rate limit, identifying User-Agent, retries with backoff."""

import time
from typing import Callable

import httpx

from app.core.config import Settings
from app.data.fetch.errors import (
    BlockedError,
    FetchError,
    FetchTimeout,
    LiveFetchDisabled,
    NotFoundError,
    ServerError,
)


def user_agent(settings: Settings) -> str:
    ua = "FaithfulTrader/0.1 (student research project; low-volume, cached, polite retrieval"
    if settings.contact_email:
        ua += f"; contact {settings.contact_email}"
    return ua + ")"


class Throttle:
    """Enforces a minimum gap between consecutive requests (shared by every live source)."""

    def __init__(self, min_interval_s: float,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.min_interval_s = min_interval_s
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None

    def wait(self) -> None:
        if self._last is not None:
            remaining = self.min_interval_s - (self._clock() - self._last)
            if remaining > 0:
                self._sleep(remaining)
        self._last = self._clock()


class PoliteClient:
    """GET/POST one request at a time with a minimum gap between requests.

    The User-Agent always names the project and cannot be overridden by callers. `session` (anything with
    get(url, headers=, timeout=, params=) and post(url, data=, headers=, timeout=)), sleep and clock can be replaced
    so tests never touch the network or really wait. `live` overrides Settings.live_fetch (used by the CLI flags).
    """

    def __init__(self, settings: Settings, session=None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 live: bool | None = None):
        self.settings = settings
        self.live = settings.live_fetch if live is None else live
        self.user_agent = user_agent(settings)
        self.session = session or httpx.Client(follow_redirects=True)
        self._sleep = sleep
        self.throttle = Throttle(settings.fetch_min_interval_s, sleep, clock)

    def get_text(self, url: str, headers: dict | None = None, params: dict | None = None, timeout: float | None = None) -> str:
        return self._request("GET", url, headers=headers, params=params, timeout=timeout).text

    def get_bytes(self, url: str, headers: dict | None = None) -> bytes:
        return self._request("GET", url, headers=headers).content

    def post_text(self, url: str, data: dict, headers: dict | None = None) -> str:
        return self._request("POST", url, data=data, headers=headers).text

    def _request(self, method: str, url: str, data: dict | None = None, headers: dict | None = None,
                 params: dict | None = None, timeout: float | None = None):
        if not self.live:
            raise LiveFetchDisabled(f"live fetching is off, refusing to request {url}")

        # the project User-Agent cannot be overridden by callers
        all_headers = {**(headers or {}), "User-Agent": self.user_agent}
        s = self.settings
        failure: FetchError | None = None
        for attempt in range(s.fetch_max_retries + 1):
            self.throttle.wait()
            try:
                kwargs = {"headers": all_headers, "timeout": timeout or s.fetch_timeout_s}
                if params:
                    kwargs["params"] = params
                if method == "POST":
                    resp = self.session.post(url, data=data, **kwargs)
                else:
                    resp = self.session.get(url, **kwargs)
            except httpx.TimeoutException:
                failure = FetchTimeout(f"timed out after {timeout or s.fetch_timeout_s}s: {url}")
            except httpx.HTTPError as exc:
                failure = ServerError(f"connection failed for {url}: {exc}")
            else:
                code = resp.status_code
                if code == 200:
                    return resp
                if code in (401, 403):
                    raise BlockedError(f"HTTP {code} from {url}; not retrying or working around it")
                if code == 404:
                    raise NotFoundError(f"HTTP 404 from {url}")
                if code == 429:
                    failure = BlockedError(f"HTTP 429 (rate limited) from {url}")
                elif code >= 500:
                    failure = ServerError(f"HTTP {code} from {url}")
                else:
                    raise FetchError(f"unexpected HTTP {code} from {url}")

            if attempt < s.fetch_max_retries:
                self._sleep(s.fetch_backoff_s * 2 ** attempt)

        assert failure is not None
        raise failure
