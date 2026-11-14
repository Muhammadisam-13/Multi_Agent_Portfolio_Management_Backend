"""The quantitative API: status codes, as_of handling, no look-ahead, ticker isolation, and that it never fetches live."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.data.quant.indicators import compute_indicators
from app.main import create_app
from tests.quant_helpers import build_test_snapshot, make_prices, settings


@pytest.fixture
def api(tmp_path):
    st, folder, res, _ = build_test_snapshot(tmp_path)
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    return TestClient(app), st, tmp_path


def test_tickers_lists_the_universe_with_names_and_sectors(client):
    rows = client.get("/tickers").json()
    assert len(rows) >= 25 and rows[0] == {"ticker": "OGDC", "name": "Oil & Gas Development Company Limited", "sector": "Oil & Gas Exploration Companies", "verified_on": "2026-11-11"}


def test_prices_default_to_the_whole_snapshot_and_carry_source_and_note(api):
    c, *_ = api
    body = c.get("/tickers/OGDC/prices").json()
    assert body["ticker"] == "OGDC" and body["source"] == "psx_dps" and body["source_url"] and "never adjusted" in body["note"] and body["corporate_actions"] == []
    assert body["rows"][-1]["date"] == "2026-11-10" and body["rows"][-1]["close"] == pytest.approx(100 + 0.3 * 179)


def test_prices_start_and_end(api):
    c, *_ = api
    rows = c.get("/tickers/ogdc/prices", params={"start": "2026-11-02", "end": "2026-11-05"}).json()["rows"]
    assert [r["date"] for r in rows] == ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05"]


def test_unknown_ticker_is_404_everywhere(api):
    c, *_ = api
    for url in ("/tickers/NOPE/prices", "/tickers/NOPE/indicators"):
        r = c.get(url)
        assert r.status_code == 404 and "NOPE" in r.json()["detail"]


@pytest.mark.parametrize("url", ["/tickers/OGDC/prices?start=yesterday", "/tickers/OGDC/prices?end=2026-13-01",
                                 "/tickers/OGDC/indicators?as_of=11/05/2026", "/market/context?as_of=soon",
                                 "/tickers/OGDC/prices?start=2026-11-05&end=2026-11-01"])
def test_bad_dates_are_422(api, url):
    assert api[0].get(url).status_code == 422


def test_no_snapshot_is_a_readable_503(tmp_path):
    st = settings(tmp_path)                                  # an empty data dir, whatever snapshots exist on this machine
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    client = TestClient(app)
    for url in ("/tickers/OGDC/prices", "/tickers/OGDC/indicators", "/market/context"):
        r = client.get(url)
        assert r.status_code == 503 and "build_snapshot" in r.json()["detail"] and "not cached" in r.json()["detail"]


def test_ticker_in_the_universe_but_not_in_the_snapshot_is_503_not_404(api):
    r = api[0].get("/tickers/PPL/prices")
    assert r.status_code == 503 and "PPL" in r.json()["detail"]


def test_as_of_defaults_to_the_newest_date_in_the_snapshot(api):
    c, *_ = api
    body = c.get("/tickers/OGDC/indicators").json()
    assert body["as_of"] == "2026-11-10" and body["item"]["date"] == "2026-11-10" and body["snapshot"] == "test"
    assert c.get("/market/context").json()["as_of"] == "2026-11-10"


def test_indicators_have_value_values_text_source_and_date(api):
    item = api[0].get("/tickers/OGDC/indicators", params={"as_of": "2026-11-05"}).json()["item"]
    assert item["kind"] == "indicator" and item["id"] == "OGDC-IND-2026-11-05" and item["source_url"]
    assert "2026-11-05" in item["text"] and "psx_dps" in item["text"] and item["values"]["rsi_14"] == 100.0


def test_no_look_ahead_through_the_api(api):
    """as_of D returns the item for D, computed from rows <= D, and nothing later - not even by id."""
    c, *_ = api
    for as_of in ("2026-10-15", "2026-11-05"):
        item = c.get("/tickers/OGDC/indicators", params={"as_of": as_of}).json()["item"]
        assert item["date"] <= as_of
        full = make_prices(180, last=date(2026, 11, 10), start_close=100, step=0.3).assign(date=lambda d: d["date"].dt.date)
        truncated = full[full["date"] <= date.fromisoformat(as_of)]
        assert item["values"]["sma_20"] == pytest.approx(compute_indicators(truncated).iloc[-1]["sma_20"], abs=1e-5)
    # a non-trading day returns the previous trading day's item, never the next one
    assert c.get("/tickers/OGDC/indicators", params={"as_of": "2026-11-07"}).json()["item"]["date"] == "2026-11-06"
    assert c.get("/tickers/OGDC/indicators", params={"as_of": "2026-09-30"}).status_code == 404     # before the first item
    ctx = c.get("/market/context", params={"as_of": "2026-11-05"}).json()
    assert ctx["items"] and all(i["date"] <= "2026-11-05" for i in ctx["items"])


def test_market_context_has_usdpkr_with_a_lag_and_says_what_is_unavailable(api):
    ctx = api[0].get("/market/context", params={"as_of": "2026-11-10"}).json()
    usd = next(i for i in ctx["items"] if i["id"].startswith("MACRO-USDPKR"))
    assert usd["ticker"] == "MACRO" and usd["date"] == "2026-11-10" and usd["id"].endswith("2026-11-09")      # Monday's rate, dated Tuesday
    assert {"VIX", "BRENT", "US10Y", "USD_BROAD", "EEM", "FM"} <= set(ctx["unavailable"])
    assert "KSE100" in ctx["indices"]
    assert any(i["id"].startswith("MACRO-KSE100") for i in ctx["items"])


def test_ticker_isolation_in_responses(api):
    c, *_ = api
    assert c.get("/tickers/HBL/indicators").json()["item"]["ticker"] == "HBL"
    assert {r["close"] for r in c.get("/tickers/HBL/prices").json()["rows"]} != {r["close"] for r in c.get("/tickers/OGDC/prices").json()["rows"]}


def test_the_api_never_fetches_live_even_with_live_fetch_on(api, monkeypatch):
    from app.data.fetch.client import PoliteClient
    from app.data.quant.sources import PsxDpsSource, PsxdataSource

    c, st, _ = api
    calls = []
    monkeypatch.setattr(PsxdataSource, "fetch_history", lambda *a, **k: calls.append("psxdata"))
    monkeypatch.setattr(PsxDpsSource, "fetch_history", lambda *a, **k: calls.append("psx_dps"))
    monkeypatch.setattr(PoliteClient, "_request", lambda *a, **k: calls.append("http"))
    live = settings(st.data_dir, live_fetch=True)
    app = create_app(live)
    app.dependency_overrides[get_settings] = lambda: live
    c = TestClient(app)
    for url in ("/tickers", "/tickers/OGDC/prices", "/tickers/OGDC/indicators", "/market/context", "/tickers/PPL/prices"):
        c.get(url)
    assert calls == []
    import app.api.quant as quant
    assert not hasattr(quant, "PriceService") and not hasattr(quant, "PriceLoader")        # no source object is even importable there


def test_a_tampered_snapshot_is_a_503_not_wrong_data(api):
    c, st, tmp = api
    p = tmp / "snapshots" / "test" / "items.jsonl"
    p.write_bytes(p.read_bytes().replace(b"OGDC", b"XXXX", 3))
    r = c.get("/tickers/OGDC/prices")
    assert r.status_code == 503 and "does not match manifest" in r.json()["detail"]


def test_a_split_is_reported_as_an_adjusted_corporate_action_and_is_not_a_return(tmp_path):
    luck = make_prices(180, last=date(2026, 11, 10), start_close=1750, step=0.0)
    luck.loc[165:, ["open", "high", "low", "close"]] = luck.loc[165:, ["open", "high", "low", "close"]].to_numpy() / 4.88
    st, folder, res, _ = build_test_snapshot(tmp_path, extra={"LUCK": luck})
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    c = TestClient(app)
    body = c.get("/tickers/LUCK/prices").json()
    [action] = body["corporate_actions"]
    assert action["status"] == "adjusted by inferred factor" and action["inferred_factor"] == 5.0 and action["move_pct_as_printed"] < -79
    day = action["date"]
    assert body["rows"][[r["date"] for r in body["rows"]].index(day)]["close"] < 400                  # the raw close stays visible
    ind = c.get("/tickers/LUCK/indicators", params={"as_of": day}).json()["item"]
    assert ind["values"]["ret_1d"] > -5 and "adjusted by inferred factor 5" in ind["text"]
    assert c.get("/tickers/LUCK/prices", params={"end": "2026-03-01"}).json()["corporate_actions"] == []


def test_market_context_reports_the_age_of_every_lagged_series(api):
    ctx = api[0].get("/market/context", params={"as_of": "2026-11-10"}).json()
    [usd] = [x for x in ctx["series"] if x["series"] == "USDPKR"]
    assert usd["observation_date"] == "2026-11-09" and usd["visible_from"] == "2026-11-10" and usd["age_days"] == 1 and not usd["stale"]
    assert "KSE100" not in {x["series"] for x in ctx["series"]}
    assert usd["age_text"].startswith("newest value is about 2026-11-09, 1 days before 2026-11-10")


def test_health_carries_the_snapshot_name_and_newest_date(api):
    client, st, _ = api
    body = client.get("/health").json()
    ctx = client.get("/market/context").json()
    assert body["snapshot_name"] == ctx["snapshot"] and body["as_of"] == ctx["as_of"]
    assert body["status"] == "ok"


def test_health_stays_200_without_a_snapshot(tmp_path):
    st = settings(tmp_path)
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    r = TestClient(app).get("/health")
    assert r.status_code == 200 and r.json()["snapshot_name"] is None and r.json()["as_of"] is None
