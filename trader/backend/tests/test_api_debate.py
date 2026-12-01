"""POST /debate, GET /debate/{run_id}, GET /debates with a scripted model and a synthetic store: success, 404 / 422 / 503 / 502, stored runs."""

import pytest
from fastapi.testclient import TestClient

from app.agents.storage import DebateRepository
from app.api.debate import get_debate_llm
from app.api.evidence import get_evidence_store
from app.core.config import get_settings
from app.db import make_engine
from app.llm import FakeLLM, ProviderUnreachable, QuotaExhausted
from app.main import create_app
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, judge_dec, make_debate_store
from tests.llm_helpers import Server, chat_ok
from tests.test_debate import client_for, scripted

WARNING = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("api-debate-store"))


@pytest.fixture
def api(store, tmp_path):
    st = dsettings(tmp_path)
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    app.dependency_overrides[get_evidence_store] = lambda: store
    holder = {"llm": FakeLLM(scripted(store, tmp_path))}
    app.dependency_overrides[get_debate_llm] = lambda: holder["llm"]
    client = TestClient(app)
    client.holder, client.settings, client.tmp, client.the_app = holder, st, tmp_path, app
    return client


BODY = {"ticker": "OGDC", "as_of": str(AS_OF), "horizon_days": 2}


def test_a_debate_returns_the_run_with_the_warning_and_stores_it(api):
    r = api.post("/debate", json=BODY)
    assert r.status_code == 200
    body = r.json()
    assert body["warning"] == WARNING and "some picks will lose" in body["note"]
    run = body["run"]
    assert run["status"] == "ok" and run["ticker"] == "OGDC" and run["horizon_days"] == 2 and run["prediction"]["direction"] == "up"
    assert [s["step"] for s in run["steps"]] == ["bull", "bear", "judge"] and run["templates"]["judge"]["sha256"]
    got = api.get(f"/debate/{run['run_id']}")
    assert got.status_code == 200 and got.json()["run"] == run and got.json()["warning"] == WARNING
    lst = api.get("/debates", params={"ticker": "ogdc", "limit": 5}).json()
    assert lst["count"] == 1 and lst["warning"] == WARNING
    s = lst["runs"][0]
    assert s["run_id"] == run["run_id"] and s["direction"] == "up" and s["status"] == "ok" and s["outcome_recorded"] is False and s["horizon_days"] == 2
    assert api.get("/debates", params={"ticker": "HBL"}).json()["count"] == 0
    assert DebateRepository(make_engine(api.settings)).get(run["run_id"]) is not None


def test_the_default_as_of_is_the_newest_date_and_a_question_is_accepted(api, store):
    ctx = context(store, api.tmp, as_of=store.latest_date())
    api.holder["llm"] = FakeLLM([bull_arg(ctx), bear_arg(ctx), judge_dec(ctx)])
    r = api.post("/debate", json={"ticker": "ogdc", "horizon_days": 2, "question": "Should I worry about the oil price?"})
    assert r.status_code == 200 and r.json()["run"]["as_of"] == str(store.latest_date()) and r.json()["run"]["question"].startswith("Should I worry")


def test_listing_is_newest_first_and_limited(api, store):
    for _ in range(3):
        api.holder["llm"] = FakeLLM(scripted(store, api.tmp))
        assert api.post("/debate", json=BODY).status_code == 200
    runs = api.get("/debates", params={"limit": 2}).json()["runs"]
    assert len(runs) == 2 and runs[0]["created_at"] >= runs[1]["created_at"]
    assert api.get("/debates").json()["count"] == 3


def test_404_for_an_unknown_ticker_or_run(api):
    assert api.post("/debate", json={**BODY, "ticker": "NOPE"}).status_code == 404
    assert api.get("/debate/does-not-exist").status_code == 404
    assert api.get("/debates", params={"ticker": "NOPE"}).status_code == 404


def test_422_for_bad_input(api):
    for body in ({**BODY, "horizon_days": 3}, {**BODY, "horizon_days": "two"}, {**BODY, "as_of": "11/05/2026"}, {"ticker": "OGDC"}, {**BODY, "question": "x" * 501},
                 {**BODY, "as_of": "2027-01-04"}, {**BODY, "as_of": "2020-01-03"}, {**BODY, "ticker": ""}):
        r = api.post("/debate", json=body)
        assert r.status_code == 422, body
    assert api.get("/debates", params={"limit": 0}).status_code == 422 and api.get("/debates", params={"limit": 999}).status_code == 422
    assert "after the newest item" in api.post("/debate", json={**BODY, "as_of": "2027-01-04"}).json()["detail"]
    assert api.holder["llm"].calls == []                                                          # nothing reached the model


def test_503_when_the_ticker_is_not_in_the_snapshot(api):
    r = api.post("/debate", json={**BODY, "ticker": "PPL"})
    assert r.status_code == 503 and "PPL" in r.json()["detail"]


def test_503_with_the_reset_time_when_the_quota_is_used_up_and_the_partial_run_is_stored(api, store):
    ctx = context(store, api.tmp)
    quota = QuotaExhausted("The daily token budget for groq model 'm' is used up (150,000 of 150,000 tokens today, LLM_TPD). It resets at 00:00 UTC (in about 5 h).", "groq", "m",
                           "2026-11-14T00:00:00+00:00")
    api.holder["llm"] = FakeLLM([bull_arg(ctx), bear_arg(ctx), quota])
    r = api.post("/debate", json=BODY)
    assert r.status_code == 503 and "resets at 00:00 UTC" in r.json()["detail"] and r.json()["error_kind"] == "quota_exhausted"
    stored = api.get(f"/debate/{r.json()['run_id']}").json()["run"]
    assert stored["status"] == "failed" and stored["failed_step"] == "judge" and stored["bull"] and stored["bear"] and stored["judge"] is None
    api.holder["llm"] = FakeLLM([ProviderUnreachable("groq could not be reached (ConnectError). Check the network and the provider's base URL.", "groq")])
    r2 = api.post("/debate", json=BODY)
    assert r2.status_code == 503 and "could not be reached" in r2.json()["detail"]
    assert {x["status"] for x in api.get("/debates").json()["runs"]} == {"failed"}


def test_502_when_the_output_is_still_invalid_after_the_retry_and_the_failed_run_is_stored(api):
    api.holder["llm"] = client_for(Server(chat_ok("not json"), chat_ok("still not json")))
    r = api.post("/debate", json=BODY)
    assert r.status_code == 502 and r.json()["error_kind"] == "invalid_output" and "did not return JSON" in r.json()["detail"]
    stored = api.get(f"/debate/{r.json()['run_id']}").json()["run"]
    assert stored["status"] == "failed" and stored["steps"][0]["raw_outputs"] == ["not json", "still not json"]


def test_with_the_fake_provider_and_no_override_it_says_what_to_set(store, tmp_path):
    st = dsettings(tmp_path)
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    app.dependency_overrides[get_evidence_store] = lambda: store
    r = TestClient(app).post("/debate", json=BODY)
    assert r.status_code == 503 and "LLM_PROVIDER" in r.json()["detail"]


def test_the_endpoint_never_fetches_live(api, monkeypatch):
    import app.data.fetch.client as client_mod
    monkeypatch.setattr(client_mod.PoliteClient, "get_text", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")), raising=False)
    st = dsettings(api.tmp, live_fetch=True)                                                    # live is ON in settings: the debate must still not fetch
    api.the_app.dependency_overrides[get_settings] = lambda: st
    assert api.post("/debate", json=BODY).status_code == 200
