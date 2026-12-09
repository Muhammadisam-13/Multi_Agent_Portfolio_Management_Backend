"""evidence.prices: loader and the /prices endpoint with MIZAN_EVIDENCE_SOURCE=database, on a fake psycopg (no network)."""
import sys
import types
from datetime import date

import pytest
from starlette.testclient import TestClient

from api.main import create_app
from mizan.data import evidence_db
from mizan.data.prices import PriceCache
from mizan.llm.fake import FakeLLM
from tests.test_api import make_settings, price_frame

URL = "postgresql://u:secret@host:5432/db"


class FakeError(Exception):
    sqlstate = None


@pytest.fixture
def db(monkeypatch):
    class Table(dict):                  # (ticker, date) -> row as given to PRICE_UPSERT
        reads = 0                       # price SELECTs made
        down = False

    table = Table()

    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, params=()):
            self.rows = []
            if sql.startswith("SELECT ticker, date, open"):
                if table.down:
                    raise FakeError()
                table.reads += 1
                self.rows = [r[0:8] for k, r in sorted(table.items()) if k[0] in params[0]]
            elif sql.startswith("SELECT ticker, count"):
                for t in sorted({k[0] for k in table}):
                    days = [k[1] for k in table if k[0] == t]
                    self.rows.append((t, len(days), min(days), max(days)))
            elif "evidence.snapshots" in sql:
                raise FakeError()      # no snapshot here: the API falls back to files
        def executemany(self, sql, seq):
            for r in seq:
                table[(r[0], r[1])] = r
        def fetchall(self): return self.rows
        def fetchone(self): return self.rows[0] if self.rows else None

    class Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def cursor(self): return Cur()
        def commit(self): pass
        def close(self): pass

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url, **kw: Conn(), Error=FakeError))
    monkeypatch.setattr(evidence_db, "_engine", lambda url: types.SimpleNamespace(raw_connection=Conn))
    return table


@pytest.fixture
def clients(db, tmp_path):
    frame = price_frame()
    PriceCache(tmp_path / "cache").put("AAA", frame, {"fetched_utc": "2026-10-13T11:00:00+00:00", "rows": len(frame)})
    evidence_db.load_prices_to_db(tmp_path / "cache", URL)
    files = make_settings(tmp_path)
    from dataclasses import replace
    database = replace(files, evidence_source="database", database_url=URL, cache_dir=tmp_path / "no-cache")
    return TestClient(create_app(files, llm=FakeLLM())), TestClient(create_app(database, llm=FakeLLM()))


@pytest.mark.parametrize("query", ["", "?start=2026-10-01&end=2026-10-03", "?as_of=2026-09-10",
                                   "?start=2026-09-01&end=2026-10-10&as_of=2026-09-10", "?start=2020-01-01&end=2020-01-05"])
def test_database_rows_equal_the_csv_rows(clients, query):
    files, database = clients
    a, b = files.get(f"/tickers/AAA/prices{query}"), database.get(f"/tickers/AAA/prices{query}")
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    if "as_of" in query:
        assert b.json() and max(r["date"] for r in b.json()) <= "2026-09-10"


def test_same_errors_from_the_database(clients):
    _, database = clients
    assert database.get("/tickers/ZZZZ/prices").status_code == 404
    assert database.get("/tickers/AAA/prices?start=2026-10-05&end=2026-10-01").status_code == 422
    assert database.get("/tickers/DDD/prices").status_code == 503


def test_health_says_files_after_a_fallback(clients):
    _, database = clients
    assert database.get("/health").json()["evidence_source"] == "files"


def test_loading_twice_does_not_duplicate(db, tmp_path):
    frame = price_frame()
    PriceCache(tmp_path / "cache").put("AAA", frame, {"fetched_utc": "2026-10-13T11:00:00+00:00", "rows": len(frame)})
    for _ in range(2):
        out = evidence_db.load_prices_to_db(tmp_path / "cache", URL)
    assert out["AAA"][0] == len(frame) == len(db)


def test_a_cache_that_disagrees_with_its_metadata_is_refused_before_connecting(db, tmp_path):
    PriceCache(tmp_path / "cache").put("AAA", price_frame(), {"fetched_utc": "2026-10-13T11:00:00+00:00", "rows": 1})
    with pytest.raises(evidence_db.EvidenceDbError, match="not usable"):
        evidence_db.load_prices_to_db(tmp_path / "cache", URL)
    assert not db


def loaded_prices(tmp_path):
    frame = price_frame()
    PriceCache(tmp_path / "cache").put("AAA", frame, {"fetched_utc": "2026-10-13T11:00:00+00:00", "rows": len(frame)})
    evidence_db.load_prices_to_db(tmp_path / "cache", URL)


def test_startup_warms_the_cache_and_requests_make_no_query(clients, db):
    _, database = clients
    assert db.reads == 1                                    # the warm-up, one query for all tickers
    for _ in range(2):
        assert database.get("/tickers/AAA/prices").status_code == 200
    assert db.reads == 1


def test_second_request_makes_no_query_and_ttl_expiry_refetches(db, tmp_path):
    loaded_prices(tmp_path)
    now = [1000.0]
    prices = evidence_db.DbPrices(URL, ttl_s=60, clock=lambda: now[0])
    first = prices.rows("AAA")
    assert db.reads == 1 and prices.rows("AAA") == first and db.reads == 1
    now[0] += 59
    prices.rows("AAA")
    assert db.reads == 1
    now[0] += 2
    assert prices.rows("AAA") == first and db.reads == 2


def test_has_tells_what_is_in_memory_without_a_query(db, tmp_path):
    loaded_prices(tmp_path)
    now = [1000.0]
    prices = evidence_db.DbPrices(URL, ttl_s=60, clock=lambda: now[0])
    assert not prices.has("AAA") and db.reads == 0
    assert prices.warm(["aaa", "NOPE"]) == 1 and db.reads == 1
    assert prices.has("aaa") and not prices.has("NOPE") and db.reads == 1
    now[0] += 61
    assert not prices.has("AAA") and db.reads == 1


def test_as_of_cap_applies_on_a_cache_hit(db, tmp_path):
    loaded_prices(tmp_path)
    prices = evidence_db.DbPrices(URL)
    latest = prices.rows("AAA")
    early = prices.rows("AAA", as_of=date(2026, 9, 10))
    assert db.reads == 1 and max(r.date for r in early) == date(2026, 9, 10)
    assert prices.rows("AAA") == latest and db.reads == 1   # the capped request did not shrink what is cached


def test_unreachable_database_at_startup_is_not_fatal(db, tmp_path, caplog):
    db.down = True
    settings = make_settings(tmp_path, evidence_source="database", database_url=URL)
    client = TestClient(create_app(settings, llm=FakeLLM()))
    assert client.get("/health").status_code == 200 and "price cache not warmed" in caplog.text
    assert client.get("/tickers/AAA/prices").status_code == 503 and "secret" not in caplog.text
