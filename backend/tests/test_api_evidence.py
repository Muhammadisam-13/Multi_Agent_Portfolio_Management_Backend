"""GET /tickers/{ticker}/bundle and GET /evidence/{id}: values, 404 / 422 / 503, no look-ahead, nothing fetches or calls a model."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.evidence.snapshot import write_snapshot
from app.schemas import EvidenceItem
from app.main import create_app
from tests.evidence_helpers import LAST, snapshot_items
from tests.signals_helpers import make_settings
from tests.test_signals_cards import build_store


def client_for(settings):
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


@pytest.fixture
def api(tmp_path):
    st, _, _ = build_store(tmp_path / "data" / "cache")
    st = st.model_copy(update={"data_dir": tmp_path / "data"})
    write_snapshot(snapshot_items(), tmp_path / "data" / "snapshots" / "syn", meta={"note": "synthetic"})
    return client_for(st)


def test_bundle_defaults_and_shape(api):
    r = api.get("/tickers/OGDC/bundle")
    assert r.status_code == 200
    b = r.json()
    assert b["as_of"] == str(LAST) and b["snapshot"] == "syn" and b["budget_tokens"] == 3500 and b["window_days"] == 30
    assert "This is AI" in b["warning"] and b["used_tokens"] <= 3500 and b["selected_items"] == len(b["selected"]) > 10
    assert b["bundle_items"] == b["selected_items"] + b["dropped_items"] and b["fingerprint"] and b["signal_store"] == "s1"
    lines = b["context"].split("\n")
    assert len(lines) == b["selected_items"] and all(ln.startswith("[") and " | " in ln for ln in lines)
    assert lines[0].startswith("[OGDC-IND-") and b["selected"][0]["group"] == "indicator summary"
    assert {s["series"] for s in b["series"]} == {"KSE100", "OGTI", "USDPKR", "BRENT"}                    # its own sector index only
    usd = next(s for s in b["series"] if s["series"] == "USDPKR")
    assert usd["age_days"] == (LAST - date.fromisoformat(usd["observation_date"])).days
    assert next(s for s in b["series"] if s["series"] == "BRENT")["age_days"] > 90


def test_budget_question_and_dropped_report(api):
    small = api.get("/tickers/OGDC/bundle", params={"budget": 300, "question": "board meeting notice"}).json()
    assert small["used_tokens"] <= 300 and small["dropped_items"] > 0 and small["question"] == "board meeting notice"
    assert all("over budget" in d["reason"] for d in small["dropped"]) and sum(small["dropped_by_kind"].values()) == small["dropped_items"]
    assert small["selected"][0]["id"].startswith("OGDC-IND-")                              # the indicator summary is always first
    big = api.get("/tickers/OGDC/bundle", params={"budget": 100000}).json()
    assert big["dropped_items"] == 0 and big["used_tokens"] > small["used_tokens"]
    assert api.get("/tickers/OGDC/bundle", params={"budget": 300, "question": "board meeting notice"}).json() == small     # deterministic


def test_no_look_ahead_and_ticker_isolation_through_the_api(api):
    for as_of in ("2026-09-30", "2026-10-23", "2026-03-02"):
        b = api.get("/tickers/HBL/bundle", params={"as_of": as_of, "budget": 100000}).json()
        assert all(s["item"]["date"] <= as_of for s in b["selected"])
        assert {s["item"]["ticker"] for s in b["selected"]} <= {"HBL", "MACRO"}
    early = api.get("/tickers/OGDC/bundle", params={"as_of": "2025-06-30"}).json()
    assert early["notes"] and "before the first item" in early["notes"][0]
    late = api.get("/tickers/OGDC/bundle", params={"as_of": "2027-01-15"}).json()
    assert "after the newest item" in late["notes"][0]


def test_bundle_errors(api, tmp_path):
    assert api.get("/tickers/NOPE/bundle").status_code == 404
    for params in ({"as_of": "2026-13-01"}, {"as_of": "yesterday"}, {"budget": 0}, {"budget": -5}, {"budget": "lots"}, {"budget": 100001}):
        assert api.get("/tickers/OGDC/bundle", params=params).status_code == 422, params
    r = api.get("/tickers/LUCK/bundle")                                                    # in the universe, not in the snapshot
    assert r.status_code == 503 and "LUCK" in r.json()["detail"]
    empty = client_for(make_settings(tmp_path / "empty"))
    r = empty.get("/tickers/OGDC/bundle")
    assert r.status_code == 503 and "snapshot" in r.json()["detail"]
    assert empty.get("/evidence/OGDC-PRICE-2026-11-11").status_code == 503


def test_no_signal_store_is_a_503_with_the_command_to_run(tmp_path):
    st = make_settings(tmp_path / "data")
    write_snapshot(snapshot_items(), tmp_path / "data" / "snapshots" / "syn", meta={})
    r = client_for(st).get("/tickers/OGDC/bundle")
    assert r.status_code == 503 and "app.signals.build" in r.json()["detail"]


def test_a_tampered_snapshot_is_a_503_not_wrong_data(api, tmp_path):
    items = tmp_path / "data" / "snapshots" / "syn" / "items.jsonl"
    items.write_bytes(items.read_bytes() + b"\n")
    assert api.get("/tickers/OGDC/bundle").status_code == 503


# --- /evidence/{id} ------------------------------------------------------------------------------------------------------------------

def test_evidence_by_id_snapshot_items_cards_summary_and_price_context(api):
    r = api.get("/evidence/OGDC-IND-2026-10-23")
    assert r.status_code == 200 and r.json()["item"]["kind"] == "indicator" and r.json()["attribution"] == []
    assert api.get("/evidence/OGDC-IND-2026-10-23", params={"as_of": "2026-10-23"}).status_code == 200
    assert api.get("/evidence/OGDC-IND-2026-10-23", params={"as_of": "2026-10-22"}).status_code == 404       # not visible yet
    card_id = next(s["id"] for s in api.get("/tickers/OGDC/bundle", params={"budget": 100000}).json()["selected"] if s["id"].startswith("QS-"))
    own = api.get(f"/evidence/{card_id}").json()
    assert own["item"]["kind"] == "qual_score" and own["as_of"] is None and "reliability" in own["item"]["details"] and "its own date" in own["as_of_note"]
    later = api.get(f"/evidence/{card_id}", params={"as_of": "2026-11-11"}).json()
    assert later["item"]["details"]["calibration_as_of"] == "2026-11-11" and later["as_of"] == "2026-11-11"
    assert api.get(f"/evidence/{card_id}", params={"as_of": "2000-01-01"}).status_code == 404
    assert api.get("/evidence/QSUM-PSX-OGDC-20261030").json()["item"]["date"] == "2026-10-30"
    assert api.get("/evidence/QSUM-PSX-OGDC-20261030", params={"as_of": "2026-10-29"}).status_code == 404
    assert api.get("/evidence/QSUM-PSX-ZZZZ-20261030").status_code == 404
    assert api.get("/evidence/OGDC-PXCTX-2026-11-11-20D").json()["item"]["values"]["trading_days"] == 20
    assert api.get("/evidence/OGDC-PXCTX-2026-11-12-20D").status_code == 404                                  # no price on that date


def test_evidence_unknown_id_bad_date_and_dawn_attribution(api):
    assert api.get("/evidence/NOPE-1").status_code == 404 and api.get("/evidence/QS-PSX-OGDC-20261030-99").status_code == 404
    assert api.get("/evidence/OGDC-IND-2026-10-23", params={"as_of": "soon"}).status_code == 422
    dawn = api.get("/evidence/MACRO-NEWS-m1").json()
    assert dawn["attribution"] == ["Source: Dawn"] and "This is AI" in dawn["warning"]


def test_the_api_never_fetches_or_calls_a_model(api, monkeypatch):
    import app.data.fetch.client as client_mod
    import app.llm as llm_pkg

    monkeypatch.setattr(llm_pkg, "get_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM called")))
    monkeypatch.setattr(client_mod.PoliteClient, "get_text", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetch")))
    assert api.get("/tickers/OGDC/bundle").status_code == 200 and api.get("/evidence/OGDC-IND-2026-10-23").status_code == 200


def test_a_snapshot_whose_item_id_clashes_with_a_card_id_is_a_503_not_a_500(tmp_path):
    st, store_, _ = build_store(tmp_path / "data" / "cache")
    st = st.model_copy(update={"data_dir": tmp_path / "data"})
    card_id = next(iter(store_.card_ids.values()))
    clash = EvidenceItem(id=card_id, ticker="OGDC", source="s", kind="announcement", date=LAST, text="clash")
    write_snapshot(snapshot_items() + [clash], tmp_path / "data" / "snapshots" / "syn", meta={})
    r = client_for(st).get("/tickers/OGDC/bundle")
    assert r.status_code == 503 and "duplicate evidence id" in r.json()["detail"]
