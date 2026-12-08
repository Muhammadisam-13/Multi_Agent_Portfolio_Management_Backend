"""build_snapshot --prices-from database, with a fake evidence.prices and a fake results fetcher. No network, no database."""
import json
import socket
from datetime import date

import pandas as pd
import pytest

from mizan.data import build_snapshot as bs
from mizan.data import evidence_db, prices
from mizan.data.evidence_db import EvidenceDbError
from mizan.fetcher.base import FetchResult
from mizan.fetcher.errors import CacheMiss, FetchError

URL = "postgresql://reader:secret-pw@db.example.invalid:5432/postgres"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("these tests must not open a connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)


def history(first="2026-04-01", last="2026-12-08") -> pd.DataFrame:
    days = [d.date() for d in pd.bdate_range(first, last)]
    n = len(days)
    return pd.DataFrame({"date": days, "open": [100.0 + i for i in range(n)], "high": [101.0 + i for i in range(n)],
                         "low": [99.0 + i for i in range(n)], "close": [100.5 + i for i in range(n)],
                         "volume": pd.array([1000 + i for i in range(n)], dtype="Int64"), "is_anomaly": [False] * n})


class NoResults:
    def __init__(self, config, **kw):
        pass

    def fetch(self, tickers):
        return FetchResult(items=[], warnings=[])


class LoaderMustNotRun:
    def __init__(self, *a, **k):
        raise AssertionError("the local price cache must not be used with --prices-from database")


@pytest.fixture
def fakes(monkeypatch):
    calls = []

    def from_db(url, ticker):
        calls.append((url, ticker))
        return history()
    monkeypatch.setattr(bs, "FinancialResultsFetcher", NoResults)
    monkeypatch.setattr(bs, "database_url", lambda: URL)
    monkeypatch.setattr(evidence_db, "price_history_from_db", from_db)
    monkeypatch.setattr(prices, "PriceLoader", LoaderMustNotRun)
    return calls


ARGS = ["--name", "snap", "--tickers", "OGDC", "HBL", "--start", "2026-04-13", "--end", "2026-12-08", "--prices-from", "database"]


def test_database_route_builds_price_items_from_evidence_prices(tmp_path, fakes):
    assert bs.main(ARGS + ["--out-dir", str(tmp_path)]) == 0
    manifest = json.loads((tmp_path / "snap" / "manifest.json").read_text())
    n = len(pd.bdate_range("2026-04-13", "2026-12-08"))
    assert manifest["items_by_type"] == {"price": 2 * n}
    assert manifest["date_range"] == ["2026-04-13", "2026-12-08"]
    assert manifest["price_source"].startswith("evidence.prices")
    assert [t for _, t in fakes] == ["OGDC", "HBL"] and all(u == URL for u, _ in fakes)
    assert (tmp_path / "snap" / "raw" / "OGDC_prices.csv").exists()


def test_database_and_cache_routes_give_the_same_items_for_the_same_rows(tmp_path, fakes, monkeypatch):
    bs.main(ARGS + ["--out-dir", str(tmp_path / "db")])

    class CacheLoader:
        def __init__(self, config):
            pass

        def load_prices(self, ticker, start, end, refresh=False):
            df = history()
            return prices.validate_prices(df[(df["date"] >= start) & (df["date"] <= end)], ticker, start, end)
    monkeypatch.setattr(prices, "PriceLoader", CacheLoader)
    bs.main(ARGS[:-2] + ["--out-dir", str(tmp_path / "cache")])
    assert (tmp_path / "db" / "snap" / "items.jsonl").read_bytes() == (tmp_path / "cache" / "snap" / "items.jsonl").read_bytes()
    assert "price_source" not in json.loads((tmp_path / "cache" / "snap" / "manifest.json").read_text())   # default manifests unchanged


def test_stale_stored_prices_stop_the_build(tmp_path, fakes, monkeypatch):
    monkeypatch.setattr(evidence_db, "price_history_from_db", lambda url, t: history(last="2026-10-13"))
    with pytest.raises(CacheMiss, match="ends on 2026-10-13.*update_prices"):
        bs.main(ARGS + ["--out-dir", str(tmp_path)])
    assert not (tmp_path / "snap").exists()


def test_a_weekend_gap_before_end_is_allowed():
    load = bs.database_prices(date(2026, 4, 13), date(2026, 12, 7), lambda t: history(last="2026-12-04"))   # Fri data, Mon --end
    assert load("OGDC")["date"].max() == date(2026, 12, 4)


def test_unknown_ticker_and_database_errors_are_fetch_errors_without_the_url():
    with pytest.raises(CacheMiss, match="no rows"):
        bs.database_prices(date(2026, 4, 13), date(2026, 12, 8), lambda t: history().iloc[0:0])("NOPE")

    def broken(t):
        raise EvidenceDbError("database error (OperationalError, sqlstate None).")
    with pytest.raises(FetchError) as info:
        bs.database_prices(date(2026, 4, 13), date(2026, 12, 8), broken)("OGDC")
    assert "secret" not in str(info.value) and "://" not in str(info.value)


def test_a_missing_volume_stops_the_build():
    df = history()
    df.loc[df.index[-1], "volume"] = pd.NA
    with pytest.raises(FetchError, match="no volume"):
        bs.database_prices(date(2026, 4, 13), date(2026, 12, 8), lambda t: df)("OGDC")


def test_no_reader_url_stops_the_build(tmp_path, fakes, monkeypatch):
    monkeypatch.setattr(bs, "database_url", lambda: "")
    with pytest.raises(FetchError, match="MIZAN_DATABASE_URL"):
        bs.main(ARGS + ["--out-dir", str(tmp_path)])


@pytest.mark.parametrize("extra", [["--refresh-prices"], ["--no-prices"]])
def test_database_route_refuses_cache_only_flags(tmp_path, extra):
    with pytest.raises(SystemExit):
        bs.main(ARGS + extra + ["--out-dir", str(tmp_path)])


def test_price_history_from_db_returns_price_columns(monkeypatch):
    rows = [(date(2026, 12, 7), 1.0, 2.0, 0.5, 1.5, 100, False), (date(2026, 12, 8), 1.5, 2.5, 1.0, 2.0, None, True)]
    seen = {}

    def fake_query(url, sql, params):
        seen.update(sql=sql, params=params)
        return rows
    monkeypatch.setattr(evidence_db, "_query", fake_query)
    df = evidence_db.price_history_from_db(URL, "ogdc")
    assert list(df.columns) == prices.PRICE_COLUMNS and len(df) == 2
    assert seen["params"] == ("OGDC",) and "ORDER BY date" in seen["sql"]
    assert str(df["volume"].dtype) == "Int64" and pd.isna(df["volume"].iloc[1])
