"""Small synthetic fixtures for the quantitative data tests. Nothing here is real PSX data."""

from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from app.core.config import Settings
from app.data.fetch.errors import FetchError, NotFoundError

FIXTURES = Path(__file__).parent / "fixtures" / "quant"      # small hand-made files, see the README there
NOW = datetime(2026, 11, 11, 12, 0, tzinfo=timezone.utc)     # 17:00 in Pakistan; rows up to 2026-11-10 are final


def make_prices(n=30, last=date(2026, 11, 10), start_close=100.0, step=1.0, volume0=1000, vol_step=10, newest_first=False):
    """n business days ending on `last`: close = start + step*i, open = close - 0.5, high = close + 1, low = close - 1."""
    days = pd.bdate_range(end=last, periods=n)
    i = np.arange(n)
    close = start_close + step * i
    df = pd.DataFrame({"date": days, "open": close - 0.5, "high": close + 1, "low": close - 1, "close": close,
                       "volume": volume0 + vol_step * i, "is_anomaly": False})
    return df.iloc[::-1].reset_index(drop=True) if newest_first else df


def random_walk(n=300, seed=7, last=date(2026, 11, 10)):
    rng = np.random.default_rng(seed)
    close = 100 * np.cumprod(1 + rng.normal(0, 0.015, n))
    days = pd.bdate_range(end=last, periods=n)
    return pd.DataFrame({"date": days.date, "open": close * (1 + rng.normal(0, 0.003, n)), "high": close * 1.01,
                         "low": close * 0.99, "close": close, "volume": rng.integers(1_000, 100_000, n).astype(float),
                         "is_anomaly": False})


class FakeSource:
    """A PriceSource that returns queued frames or raises queued errors, and counts its calls."""

    def __init__(self, name="fake", *results):
        self.name = name
        self.results = list(results)
        self.calls: list[str] = []

    def source_url(self, symbol, kind="stock"):
        return f"https://example.invalid/{self.name}/{symbol}"

    def fetch_history(self, symbol, kind="stock"):
        self.calls.append(symbol)
        r = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if isinstance(r, Exception):
            raise r
        return r.copy()


class FakeTime:
    def __init__(self):
        self.now, self.sleeps = 0.0, []

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s

    def clock(self):
        return self.now


def settings(tmp_path, **kw) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path, **kw)


class Boom(FetchError):
    pass


# --- a small built snapshot, shared by the builder and API tests ---------------------------------------------------

import json  # noqa: E402

from app.data.build_snapshot import build  # noqa: E402
from app.data.fetch.client import Throttle  # noqa: E402
from app.data.quant.calendar import TradingCalendar  # noqa: E402
from app.data.quant.macro import MacroLoader  # noqa: E402
from app.data.quant.prices import PriceLoader, PriceService  # noqa: E402
from app.evidence.snapshot import write_snapshot  # noqa: E402

UNIVERSE = {"stocks": [{"ticker": "OGDC", "names": ["Oil and Gas Development Company Limited"], "sector": "Oil and Gas Exploration"},
                       {"ticker": "HBL", "names": ["Habib Bank Limited"], "sector": "Commercial Banks"},
                       {"ticker": "OLD", "names": ["Old Stale Limited"], "sector": "Cement"}],
            "indices": [{"code": "KSE100", "name": "KSE-100 Index", "role": "benchmark"}]}


class FakeMacroClient:
    """Serves one USD/PKR answer; every other macro source answers 404 (so it is reported unavailable)."""

    def __init__(self, text=None, error=None):
        self.text, self.error, self.calls = text, error, 0

    def get_text(self, url, headers=None, params=None):
        self.calls += 1
        if self.error:
            raise self.error
        if "frankfurter" not in url:
            raise NotFoundError(f"HTTP 404 from {url} (not served by this fake)")
        return self.text or json.dumps([{"date": d.isoformat(), "base": "USD", "quote": "PKR", "rate": 280.0 + i * 0.1}
                                        for i, d in enumerate(pd.bdate_range("2026-09-01", "2026-11-11").date)])

    def get_bytes(self, url, headers=None):
        raise NotFoundError(f"HTTP 404 from {url} (not served by this fake)")


class PerSymbolSource(FakeSource):
    """A PriceSource that answers per symbol from a dict (a frame, or an exception to raise)."""

    def __init__(self, name, answers):
        super().__init__(name)
        self.answers = answers

    def fetch_history(self, symbol, kind="stock"):
        self.calls.append(symbol)
        r = self.answers[symbol]
        if isinstance(r, Exception):
            raise r
        return r.copy()


def fake_service(tmp_path, answers, live=True):
    src = PerSymbolSource("psx_dps", answers)
    t = FakeTime()
    return PriceService(PriceLoader(settings(tmp_path), src, live, Throttle(0, t.sleep, t.clock), now=lambda: NOW)), src


def build_test_snapshot(tmp_path, start=date(2026, 10, 1), end=date(2026, 11, 10), macro_error=None, extra=None):
    """Build a snapshot of OGDC and HBL (180 business days of synthetic prices) plus a KSE-100 series and USD/PKR."""
    answers = {"OGDC": make_prices(180, last=date(2026, 11, 10), start_close=100, step=0.3),
               "HBL": make_prices(180, last=date(2026, 11, 10), start_close=50, step=0.1),
               "KSE100": make_prices(180, last=date(2026, 11, 10), start_close=40000, step=50), **(extra or {})}
    st = settings(tmp_path)
    svc, src = fake_service(tmp_path, answers)
    upath = tmp_path / "universe.json"
    upath.write_text(json.dumps(UNIVERSE), encoding="utf-8")
    macro = MacroLoader(st, FakeMacroClient(error=macro_error), TradingCalendar(), tmp_path / "cache", live=True, now=lambda: NOW)
    tickers = ["OGDC", "HBL"] + [t for t in (extra or {}) if t != "KSE100"]
    res = build(st, svc, macro, tickers, start, end, universe_path=upath, log=lambda *_: None)
    folder = write_snapshot(res.items, tmp_path / "snapshots" / "test", meta=res.meta, raw_files=res.raw_files)
    return st, folder, res, src
