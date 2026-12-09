"""Advisor build plan B1: the portfolio builder's prices from evidence.prices (Mizan D23) through Mizan's DbPrices memory cache.
The database is a fake (Mizan's pooled query is replaced by an in-memory table): no network, no real URL."""

from datetime import date

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.api.portfolio import get_market
from app.core.config import get_settings
from app.main import create_app
from app.portfolio.market import MarketData, MarketDataError
from app.portfolio.prices_db import SOURCE, DbPriceFrames, PriceDbError, prices_from_database
from tests.mizan_bridge_helpers import LAST_PRICE, bsettings, mizan_items, price_frame
from tests.portfolio_helpers import psettings

import mizan.data.evidence_db as evidence_db      # importable: the bridge helpers put the repo root on the path

URL = "postgresql://reader:secret-pw@db.example:5432/postgres"


class FakePrices:
    """evidence.prices as {ticker: frame}; counts the queries and can be switched off."""

    def __init__(self, frames):
        self.frames, self.reads, self.down = frames, 0, False

    def query(self, url, sql, params):
        assert url == URL and "evidence.prices" in sql
        if self.down:
            raise evidence_db.EvidenceDbError("database error (OperationalError).")
        self.reads += 1
        out = []
        for t in sorted(params[0]):
            f = self.frames.get(t)
            if f is not None:
                out += [(t, r.date, r.open, r.high, r.low, r.close, r.volume, r.is_anomaly) for r in f.itertuples(index=False)]
        return out


@pytest.fixture
def db(monkeypatch):
    fake = FakePrices({"OGDC": price_frame("OGDC", 100.0), "HBL": price_frame("HBL", 150.0), "PSO": price_frame("PSO", 300.0),
                       "ZZZUNASKED": price_frame("ZZZUNASKED", 10.0)})
    monkeypatch.setattr(evidence_db, "_pooled_query", fake.query)
    return fake


def db_settings(tmp_path, snapshots=None, **kw):
    return bsettings(tmp_path, snapshots or tmp_path / "none").model_copy(
        update={"mizan_evidence_source": "database", "mizan_database_url": URL, **kw})


def test_database_prices_only_with_all_three_settings(tmp_path):
    assert prices_from_database(db_settings(tmp_path))
    assert not prices_from_database(psettings(tmp_path))                                                     # the default: files
    assert not prices_from_database(db_settings(tmp_path).model_copy(update={"evidence_source": "faithful"}))
    assert not prices_from_database(db_settings(tmp_path).model_copy(update={"mizan_evidence_source": "files"}))
    assert not prices_from_database(db_settings(tmp_path).model_copy(update={"mizan_database_url": " "}))


def test_one_query_for_many_tickers_then_the_memory_cache(tmp_path, db):
    now = [1000.0]
    src = DbPriceFrames(URL, ttl_s=60, clock=lambda: now[0])
    frames = src.frames(["ogdc", "HBL", "NOPE"])
    assert db.reads == 1 and sorted(frames) == ["HBL", "OGDC"] and frames["OGDC"]["date"].iloc[-1] == LAST_PRICE
    assert list(frames["OGDC"].columns) == ["date", "open", "high", "low", "close", "volume", "is_anomaly"]
    src.frames(["OGDC", "HBL"])
    assert db.reads == 1                                              # served from memory
    now[0] += 61
    src.frames(["OGDC", "HBL"])
    assert db.reads == 2                                              # after the TTL: one new batch read


def test_as_of_cuts_every_frame_and_a_cache_hit_does_not_shrink_the_cache(tmp_path, db):
    src = DbPriceFrames(URL)
    early = src.frames(["OGDC", "HBL"], as_of=date(2026, 9, 1))
    assert all(f["date"].max() <= date(2026, 9, 1) for f in early.values())
    assert src.frames(["OGDC"])["OGDC"]["date"].max() == LAST_PRICE and db.reads == 1


def test_database_errors_never_show_the_url(tmp_path, db):
    db.down = True
    with pytest.raises(PriceDbError) as e:
        DbPriceFrames(URL).frames(["OGDC"])
    assert "secret-pw" not in str(e.value) and "db.example" not in str(e.value) and "evidence.prices" in str(e.value)


def test_market_from_the_database_names_its_newest_date_and_the_view_is_cut(tmp_path, db):
    s = db_settings(tmp_path)
    m = MarketData.from_database(DbPriceFrames.from_settings(s), ["OGDC", "PSO"], s, {"OGDC-IND-2026-10-09"})
    assert m.name == f"evidence.prices to {LAST_PRICE.isoformat()}" and m.tickers() == ["OGDC", "PSO"]
    view = m.as_of(date(2026, 10, 9))
    assert max(f["date"].max() for f in view.frames.values()) <= date(2026, 10, 9)
    assert m.item_ids == {"OGDC-IND-2026-10-09"}
    with pytest.raises(MarketDataError, match="no rows"):
        MarketData.from_database(DbPriceFrames.from_settings(s), ["NOPE"], s)
    assert "central database" in SOURCE


@pytest.fixture
def db_api(tmp_path, db, monkeypatch):
    """The API in database mode: the Mizan snapshot and the prices both come from fakes."""
    monkeypatch.setattr(evidence_db, "read_snapshot_from_db", lambda name, url: (mizan_items(), {"created_utc": "2026-10-15T00:00:00+00:00"}))
    monkeypatch.setattr(evidence_db, "latest_snapshot_name", lambda url: "bridge-test")
    s = db_settings(tmp_path)
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    c = TestClient(app)
    c.s, c.app = s, app
    return c


def market_of(api) -> MarketData:
    """The MarketData the API's get_market dependency gives, through a probe route added once per app."""
    holder = api.app.state.__dict__.setdefault("_probe", {})
    if not holder:
        holder["ready"] = True

        @api.app.get("/_test_market")
        def _probe(m: MarketData = Depends(get_market)):
            holder["m"] = m
            return {"name": m.name}

    r = api.get("/_test_market")
    assert r.status_code == 200, r.text
    return holder["m"]


def test_get_market_reads_the_database_for_the_snapshot_and_universe_tickers(db_api, db):
    m = market_of(db_api)
    assert m.name == f"evidence.prices to {LAST_PRICE.isoformat()}"
    assert "OGDC" in m.tickers() and "HBL" in m.tickers()                       # snapshot tickers
    assert "PSO" in m.tickers()                                                  # a universe.json ticker the snapshot does not hold
    assert "ZZZUNASKED" not in m.tickers()                                       # in the table, but neither in the snapshot nor in universe.json
    assert m.item_ids is not None and any(i.startswith("OGDC-IND-") for i in m.item_ids)
    reads = db.reads
    assert market_of(db_api) is m and db.reads == reads                         # cached in the app


def test_suggest_in_database_mode_refuses_an_as_of_after_the_newest_price(db_api):
    r = db_api.post("/suggest", json={"as_of": "2026-12-31"})
    assert r.status_code == 422 and f"evidence.prices to {LAST_PRICE.isoformat()}" in r.json()["detail"]


def test_an_unreachable_price_table_is_a_503_without_the_url(db_api, db):
    db.down = True
    r = db_api.post("/suggest", json={"as_of": "2026-10-09"})
    assert r.status_code == 503 and "secret-pw" not in r.text and "evidence.prices" in r.json()["detail"]


def test_files_stay_the_default(tmp_path, db):
    s = psettings(tmp_path)
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    r = TestClient(app).post("/suggest", json={})
    assert r.status_code == 503 and db.reads == 0                               # no snapshot files in the temp folder, and no database read


def test_the_builder_runs_on_database_prices_and_sees_nothing_after_as_of(tmp_path, db, monkeypatch):
    """The existing builder, unchanged, on a MarketData read from evidence.prices; stored runs only (none exist), so no model is involved."""
    from app.portfolio.builder import build_suggestion
    from app.portfolio.debates import DebateSource
    from app.portfolio.market import AsOfView
    from tests.portfolio_helpers import debate_repo, profile

    s = db_settings(tmp_path)
    m = MarketData.from_database(DbPriceFrames.from_settings(s), ["OGDC", "HBL"], s)
    as_of = date(2026, 10, 9)
    seen = []
    real = AsOfView.__init__

    def spy(self, frames, d, *a, **kw):
        seen.append(max(f["date"].max() for f in frames.values() if len(f)))
        real(self, frames, d, *a, **kw)

    monkeypatch.setattr(AsOfView, "__init__", spy)
    sug = build_suggestion(profile(), m, DebateSource(debate_repo(s), s, None, stored_only=True), s, as_of=as_of, tickers=["OGDC"])
    assert sug.snapshot == f"evidence.prices to {LAST_PRICE.isoformat()}" and sug.as_of == as_of
    assert seen and max(seen) <= as_of
