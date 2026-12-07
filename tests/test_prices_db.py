"""evidence.prices: loader and the /prices endpoint with MIZAN_EVIDENCE_SOURCE=database, on a fake psycopg (no network)."""
import socket
import sys
import types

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
    table: dict[tuple, tuple] = {}      # (ticker, date) -> row as given to PRICE_UPSERT

    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, params=()):
            self.rows = []
            if sql.startswith("SELECT date, open"):
                self.rows = [r[1:8] for k, r in sorted(table.items()) if k[0] == params[0]]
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

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=lambda url, **kw: Conn(), Error=FakeError))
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
