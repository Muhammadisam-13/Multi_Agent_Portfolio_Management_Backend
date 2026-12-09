"""Prompt 8 API: profile, holdings, questionnaire, POST /suggest as a background job (progress, one job at a time, a quota error that keeps the suggestion),
suggestions, the paper portfolio, outcomes; 404 / 422 / 503; CORS for PUT and DELETE. No model: stored runs, or FakeLLM with a stubbed pipeline."""

import threading
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.agents.schemas import DebateRun
from app.api.portfolio import get_evidence_key, get_market, get_store_factory, get_suggest_llm
from app.core.config import get_settings
from app.llm import FakeLLM
from app.main import create_app
from app.portfolio import debates as debates_mod
from app.portfolio.risk import QUESTION_IDS
from tests.portfolio_helpers import AS_OF, debate_repo, market, pred, psettings, run_with, store_runs

WARNING = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."
PROFILE = {"capital_pkr": 1_000_000, "horizon_days": 2, "target_return_pct": 0.5, "max_loss_per_trade_pct": 1.0, "max_loss_per_day_pct": 2.0,
           "risk_level": "moderate", "experience_level": "beginner", "sectors_to_avoid": [], "max_stocks": 5, "shariah_only": False,
           "holdings": [{"ticker": "HBL", "quantity": 100, "avg_buy_price": 230}]}


@pytest.fixture
def api(tmp_path):
    s = psettings(tmp_path)
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    m = market(s)
    app.dependency_overrides[get_market] = lambda: m
    holder = {"llm": None}
    app.dependency_overrides[get_suggest_llm] = lambda: holder["llm"]
    app.dependency_overrides[get_store_factory] = lambda: (lambda: object())
    app.dependency_overrides[get_evidence_key] = lambda: None          # evidence of stored runs not checked here (tests/test_suggest_evidence.py)
    c = TestClient(app)
    c.s, c.m, c.holder, c.app = s, m, holder, app
    return c


def wait(api, job_id, timeout=20):
    return api.app.state.jobs.wait(job_id, timeout)


def suggest(api, **body):
    r = api.post("/suggest", json={"as_of": str(AS_OF), **body})
    assert r.status_code == 200, r.text
    return r.json()["job"]


def test_profile_round_trip_with_questionnaire_and_errors(api):
    r = api.get("/profile")
    assert r.status_code == 200 and r.json()["warning"] == WARNING and r.json()["profile"]["holdings"] == []
    body = {**PROFILE, "questionnaire_answers": {q: 3 for q in QUESTION_IDS}, "shariah_only": True}
    r = api.put("/profile", json=body)
    out = r.json()
    assert r.status_code == 200 and out["profile"]["risk_level"] == "aggressive" and out["profile"]["experience_level"] == "expert"
    assert out["profile"]["holdings"][0]["ticker"] == "HBL" and out["risk_params"]["max_weight"] == 0.25 and "switched off" in out["shariah"]
    assert api.get("/profile").json()["profile"]["capital_pkr"] == 1_000_000
    assert api.put("/profile", json={**PROFILE, "holdings": [{"ticker": "NOPE", "quantity": 1, "avg_buy_price": 1}]}).status_code == 404
    assert api.put("/profile", json={**PROFILE, "sectors_to_avoid": ["Space mining"]}).status_code == 422
    assert api.put("/profile", json={**PROFILE, "horizon_days": 3}).status_code == 422
    assert api.put("/profile", json={**PROFILE, "questionnaire_answers": {"goal": 1}}).status_code == 422


def test_holdings_and_questionnaire_endpoints(api):
    r = api.post("/holdings", json={"ticker": "ogdc", "quantity": 500, "avg_buy_price": 300})
    assert r.status_code == 200 and r.json()["warning"] == WARNING
    hid = r.json()["id"]
    rows = api.get("/holdings").json()["holdings"]
    assert rows == [{"id": hid, "ticker": "OGDC", "quantity": 500, "avg_buy_price": 300.0, "buy_date": None}]
    assert api.post("/holdings", json={"ticker": "NOPE", "quantity": 1, "avg_buy_price": 1}).status_code == 404
    assert api.post("/holdings", json={"ticker": "OGDC", "quantity": 0, "avg_buy_price": 1}).status_code == 422
    assert api.delete(f"/holdings/{hid}").status_code == 200 and api.get("/holdings").json()["holdings"] == []
    assert api.delete(f"/holdings/{hid}").status_code == 404
    q = api.get("/questionnaire").json()
    assert len(q["questions"]) == 8 and "assumptions" in q["note"]
    sc = api.post("/questionnaire/score", json={"answers": {k: 1 for k in QUESTION_IDS}}).json()["score"]
    assert sc["level"] == "conservative" and sc["total"] == 8
    assert api.post("/questionnaire/score", json={"answers": {"goal": 2}}).status_code == 422


def test_suggest_runs_as_a_job_and_the_suggestion_can_be_read(api):
    store_runs(debate_repo(api.s), run_with("PPL", pred("PPL", "up", 0.8), pred("PPL", "up", 0.8)))
    api.put("/profile", json=PROFILE)
    job = suggest(api, tickers=["PPL", "OGDC"])
    assert job["status"] in ("queued", "running", "done")
    done = wait(api, job["job_id"])
    assert done.status == "done" and done.suggestion_id and done.error is None
    j = api.get(f"/jobs/{job['job_id']}").json()
    assert j["job"]["suggestion_id"] == done.suggestion_id and j["warning"] == WARNING
    sug = api.get(f"/suggestions/{done.suggestion_id}").json()
    assert sug["warning"] == WARNING and sug["suggestion"]["notice"] == WARNING
    acts = {a["ticker"]: a["action"] for a in sug["suggestion"]["actions"]}
    assert acts == {"HBL": "HOLD", "PPL": "BUY", "OGDC": "NO ACTION"}
    lst = api.get("/suggestions", params={"limit": 5}).json()
    assert lst["count"] == 1 and lst["suggestions"][0]["actions"]["PPL"] == "BUY" and lst["suggestions"][0]["outcome_recorded"] is False


def test_job_progress_one_at_a_time_and_a_quota_error_keeps_the_suggestion(api, monkeypatch):
    gate, entered = threading.Event(), threading.Event()
    calls = []

    def pipeline(ticker, as_of, h, llm, settings, store, level=None):
        calls.append(ticker)
        if len(calls) == 1:
            entered.set()
            gate.wait(10)
            return run_with(ticker, pred(ticker, "up", 0.8), pred(ticker, "up", 0.8), level=level)
        from app.llm.errors import QuotaExhausted
        llm.last_error = QuotaExhausted("quota", "groq", "m", "2026-11-15T00:00:00+00:00")
        return DebateRun(run_id="q" * 32, created_at=datetime.now(timezone.utc), ticker=ticker, as_of=as_of, horizon_days=h, status="failed",
                         error="judge: daily quota used up; it resets at 00:00 UTC", error_kind="quota_exhausted")

    monkeypatch.setattr(debates_mod, "run_faithful_debate", pipeline)
    api.holder["llm"] = FakeLLM([])
    first = suggest(api, tickers=["PPL", "OGDC"], max_debates=2)
    assert entered.wait(10)
    second = suggest(api, tickers=["PPL"], max_debates=1)
    now = api.get(f"/jobs/{first['job_id']}").json()["job"]
    assert now["status"] == "running" and now["stage"] == "debating" and now["progress"].endswith("1 of 2") and now["total"] == 2
    assert api.get(f"/jobs/{second['job_id']}").json()["job"]["status"] == "queued"
    gate.set()
    done = wait(api, first["job_id"])
    assert done.status == "failed" and done.error_kind == "quota_exhausted" and done.resets_at == "2026-11-15T00:00:00+00:00"
    assert done.suggestion_id and "still built" in done.error
    sug = api.get(f"/suggestions/{done.suggestion_id}").json()["suggestion"]
    assert sum(a["action"] == "BUY" for a in sug["actions"]) == 1
    wait(api, second["job_id"])


def test_suggest_input_errors_and_unknown_ids(api):
    assert api.post("/suggest", json={"horizon_days": 3}).status_code == 422
    assert api.post("/suggest", json={"as_of": "2027-01-01"}).status_code == 422
    assert api.post("/suggest", json={"tickers": ["NOPE"]}).status_code == 404
    assert api.get("/jobs/nope").status_code == 404 and api.get("/suggestions/nope").status_code == 404
    assert api.post("/paper/accept", json={"suggestion_id": "nope"}).status_code == 404
    assert api.post("/outcomes/resolve", json={"suggestion_id": "nope"}).status_code == 404


def test_paper_accept_portfolio_outcomes_and_summary(api):
    store_runs(debate_repo(api.s), run_with("PPL", pred("PPL", "up", 0.8), pred("PPL", "up", 0.8)))
    api.put("/profile", json=PROFILE)
    sid = wait(api, suggest(api, tickers=["PPL"])["job_id"]).suggestion_id
    r = api.post("/paper/accept", json={"suggestion_id": sid})
    assert r.status_code == 200 and r.json()["notice"] == WARNING
    paper = r.json()["paper"]
    assert paper["exists"] and paper["trades"][0]["status"] == "filled" and paper["trades"][0]["ticker"] == "PPL"
    assert api.post("/paper/accept", json={"suggestion_id": sid}).status_code == 422
    assert api.get("/paper/portfolio").json()["paper"]["data_through"] == str(api.m.latest_date())
    out = api.post("/outcomes/resolve", json={"suggestion_id": sid})
    assert out.status_code == 200 and {p["ticker"] for p in out.json()["outcome"]["picks"]} == {"HBL", "PPL"}
    assert api.get(f"/suggestions/{sid}").json()["suggestion"]["outcome"] is not None
    body = api.get("/outcomes/summary").json()
    assert body["warning"] == WARNING and body["summary"]["resolved"] == 1 and body["summary"]["picks"] == 2
    late = wait(api, api.post("/suggest", json={"as_of": str(api.m.latest_date()), "tickers": ["PPL"]}).json()["job"]["job_id"]).suggestion_id
    r = api.post("/outcomes/resolve", json={"suggestion_id": late})
    assert r.status_code == 422 and "cannot resolve yet" in r.json()["detail"]


def test_503_without_a_snapshot_and_cors_for_put_and_delete(tmp_path):
    s = psettings(tmp_path)
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    c = TestClient(app)
    assert c.post("/suggest", json={}).status_code == 503 and c.get("/paper/portfolio").status_code == 503
    for method in ("PUT", "DELETE"):
        r = c.options("/profile", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": method})
        assert r.status_code == 200 and method in r.headers["access-control-allow-methods"]


def test_put_holding_keeps_the_id_and_order(api):
    a = api.post("/holdings", json={"ticker": "OGDC", "quantity": 500, "avg_buy_price": 300}).json()["id"]
    b = api.post("/holdings", json={"ticker": "HBL", "quantity": 10, "avg_buy_price": 200}).json()["id"]
    r = api.put(f"/holdings/{a}", json={"ticker": "ppl", "quantity": 7, "avg_buy_price": 111.5, "buy_date": "2026-01-05"})
    assert r.status_code == 200 and r.json()["id"] == a and r.json()["warning"] == WARNING
    rows = api.get("/holdings").json()["holdings"]
    assert [x["id"] for x in rows] == [a, b]
    assert rows[0] == {"id": a, "ticker": "PPL", "quantity": 7, "avg_buy_price": 111.5, "buy_date": "2026-01-05"}
    assert rows[1]["ticker"] == "HBL"


def test_put_holding_errors(api):
    a = api.post("/holdings", json={"ticker": "OGDC", "quantity": 5, "avg_buy_price": 3}).json()["id"]
    assert api.put("/holdings/9999", json={"ticker": "OGDC", "quantity": 1, "avg_buy_price": 1}).status_code == 404
    assert api.put(f"/holdings/{a}", json={"ticker": "NOPE", "quantity": 1, "avg_buy_price": 1}).status_code == 404
    assert api.put(f"/holdings/{a}", json={"ticker": "OGDC", "quantity": 0, "avg_buy_price": 1}).status_code == 422
    assert api.get("/holdings").json()["holdings"][0]["quantity"] == 5


def test_the_same_request_while_it_runs_returns_the_running_job(api, monkeypatch):
    gate, entered, calls = threading.Event(), threading.Event(), []

    def pipeline(ticker, as_of, h, llm, settings, store, level=None):
        calls.append(ticker)
        entered.set()
        gate.wait(10)
        return run_with(ticker, pred(ticker, "up", 0.8), pred(ticker, "up", 0.8), level=level)

    monkeypatch.setattr(debates_mod, "run_faithful_debate", pipeline)
    api.holder["llm"] = FakeLLM([])
    api.put("/profile", json=PROFILE)
    r1 = api.post("/suggest", json={"as_of": str(AS_OF), "tickers": ["PPL"], "max_debates": 1}).json()
    assert entered.wait(10) and r1["reused"] is None
    r2 = api.post("/suggest", json={"as_of": str(AS_OF), "tickers": ["PPL"], "max_debates": 1}).json()
    r3 = api.post("/suggest", json={"as_of": str(AS_OF), "tickers": ["ppl"], "max_debates": 1}).json()
    assert r2["reused"] == "running" and r2["job"]["job_id"] == r1["job"]["job_id"] == r3["job"]["job_id"]
    other = api.post("/suggest", json={"as_of": str(AS_OF), "tickers": ["PPL"], "max_debates": 0}).json()      # a different request starts its own job
    assert other["reused"] is None and other["job"]["job_id"] != r1["job"]["job_id"]
    gate.set()
    wait(api, r1["job"]["job_id"])
    wait(api, other["job"]["job_id"])
    assert len(calls) == 1                                                                                     # one debate, not three
    assert len(api.get("/suggestions").json()["suggestions"]) == 2


def test_the_same_request_after_it_is_stored_returns_the_stored_suggestion(api):
    api.put("/profile", json=PROFILE)
    first = api.post("/suggest", json={"as_of": str(AS_OF), "horizon_days": 2, "max_debates": 0}).json()
    sid = wait(api, first["job"]["job_id"]).suggestion_id
    assert sid and first["reused"] is None
    again = api.post("/suggest", json={"as_of": str(AS_OF), "horizon_days": 2, "max_debates": 0}).json()
    assert again["reused"] == "stored" and again["job"]["status"] == "done" and again["job"]["suggestion_id"] == sid
    assert api.get(f"/jobs/{again['job']['job_id']}").json()["job"]["suggestion_id"] == sid
    assert len(api.get("/suggestions").json()["suggestions"]) == 1
    # another horizon, or another profile, is a new request
    other = api.post("/suggest", json={"as_of": str(AS_OF), "horizon_days": 5, "max_debates": 0}).json()
    assert other["reused"] is None
    wait(api, other["job"]["job_id"])
    api.put("/profile", json={**PROFILE, "capital_pkr": 2_000_000})
    changed = api.post("/suggest", json={"as_of": str(AS_OF), "horizon_days": 2, "max_debates": 0}).json()
    assert changed["reused"] is None
    wait(api, changed["job"]["job_id"])
