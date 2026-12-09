"""Advisor B3b (D49): POST /advise/starter and GET /advise/jobs/{id}: the code answer at once, the job that debates the picks (stored runs first with
/suggest's reuse rule, at most ADVISOR_STARTER_MAX_NEW_DEBATES new ones), the swaps (do no harm), the checked explanation and its template
fallback, the errors, no look-ahead, and the warm-up. Synthetic prices; FakeLLM and a stubbed debate pipeline only; no network."""

import threading
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

import app.portfolio.market as market_mod
from app.advisor.data import AdvisorData
from app.advisor.explain import ExplanationReply
from app.advisor.starter import build_starter
from app.advisor.starter_schemas import SOME_PICKS_WILL_LOSE, DebateView, StarterRequest
from app.agents.schemas import DebateRun
from app.api.advisor import get_advisor_data, get_explain_llm, start_warm, wait_for_warm, warm_advisor
from app.api.portfolio import get_evidence_key, get_store_factory, get_suggest_llm
from app.core.config import Settings, get_settings
from app.llm import FakeLLM
from app.llm.base import LLMUnavailable
from app.main import create_app
from app.portfolio import debates as debates_mod
from app.portfolio.market import MarketData
from app.portfolio.wording import banned_hits
from tests.advisor_fixtures import END, realistic_frames, realistic_universe
from tests.portfolio_helpers import debate_repo, pred, run_with, store_runs

WARNING = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."
BODY = {"amount_pkr": 1_000_000, "risk_level": "Balanced", "goal": "balanced", "horizon": "1_3y", "experience": "beginner"}
H, LEVEL = 5, "L1"


def make_data(s: Settings, seed: int = 7, frames=None) -> AdvisorData:
    fr = frames if frames is not None else realistic_frames(40, 600, seed=seed)
    return AdvisorData(MarketData(fr, "synthetic (realistic)", s), [], s, "synthetic", realistic_universe(fr), sorted(fr))


_DATA: dict = {}


def shared_data() -> AdvisorData:
    """One AdvisorData for the module (its scorebook and view are computed once); the advisor settings it reads are the defaults."""
    if "d" not in _DATA:
        _DATA["d"] = make_data(Settings(_env_file=None))
    return _DATA["d"]


@pytest.fixture
def api(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, database_url=f"sqlite:///{(tmp_path / 'a.db').as_posix()}", advisor_warm_on_start=False)
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    holder = {"llm": None, "explain": (None, "no model in this test"), "key": None, "data": shared_data(), "settings": s}
    app.dependency_overrides[get_advisor_data] = lambda: holder["data"]
    app.dependency_overrides[get_suggest_llm] = lambda: holder["llm"]
    app.dependency_overrides[get_store_factory] = lambda: (lambda: object())
    app.dependency_overrides[get_evidence_key] = lambda: holder["key"]
    app.dependency_overrides[get_explain_llm] = lambda: (lambda backend: holder["explain"])
    c = TestClient(app)
    c.app, c.holder, c.s = app, holder, s
    return c


def use_settings(api, **kw):
    s = api.s.model_copy(update=kw)
    api.app.dependency_overrides[get_settings] = lambda: s
    api.s = s


def post(api, **body):
    r = api.post("/advise/starter", json={**BODY, **body})
    assert r.status_code == 200, r.text
    return r.json()


def finish(api, out, timeout=60):
    api.app.state.advice_jobs.wait(out["job"]["job_id"], timeout)
    r = api.get(f"/advise/jobs/{out['job']['job_id']}")
    assert r.status_code == 200, r.text
    return r.json()


def code_picks(**body) -> list[str]:
    b = {**BODY, **body}
    req = StarterRequest(amount_pkr=b["amount_pkr"], risk_level=b["risk_level"], goal=b["goal"], horizon=b["horizon"], experience=b["experience"],
                         as_of=END)
    return [p.ticker for p in build_starter(req, shared_data()).picks]


def stored(api, ticker, direction="up", composite=0.75, contested=False, abstained=False, question=None, bundle_hash=None, as_of=END,
           level=LEVEL, h=H) -> DebateRun:
    p = pred(ticker, direction, 0.7, abstained=abstained, as_of=as_of, h=h)
    run = run_with(ticker, p, p, as_of=as_of, h=h, level=level, contested=contested)
    run = run.model_copy(update={"faithfulness": run.faithfulness.model_copy(update={"composite": composite}), "question": question,
                                 "bundle_hash": bundle_hash or ""})
    store_runs(debate_repo(api.s), run)
    return run


def stub_pipeline(monkeypatch, decide=None, gate=None, entered=None):
    """New debates without a model: `decide(ticker, n)` -> "up" / "down" / ("quota",); n counts the calls from 1."""
    calls: list[str] = []

    def pipeline(ticker, as_of, h, llm, settings, store, level=None):
        calls.append(ticker)
        if entered is not None:
            entered.set()
        if gate is not None:
            gate.wait(10)
        d = decide(ticker, len(calls)) if decide else "up"
        if d == "quota":
            from app.llm.errors import QuotaExhausted
            llm.last_error = QuotaExhausted("quota", "groq", "m", "2026-12-10T00:00:00+00:00")
            return DebateRun(run_id="q" * 32, created_at=datetime.now(timezone.utc), ticker=ticker, as_of=as_of, horizon_days=h, status="failed",
                             error="judge: daily quota used up; it resets at 00:00 UTC", error_kind="quota_exhausted")
        p = pred(ticker, d, 0.7, as_of=as_of, h=h)
        return run_with(ticker, p, p, as_of=as_of, h=h, level=level)

    monkeypatch.setattr(debates_mod, "run_faithful_debate", pipeline)
    return calls


# --- step 1: the route --------------------------------------------------------------------------------------------------------------------
def test_post_answers_from_code_at_once_with_a_job_and_the_job_finishes(api):
    out = post(api)
    a = out["advice"]
    assert out["warning"] == WARNING and out["job"]["kind"] == "starter" and out["job"]["status"] in ("queued", "running", "done")
    assert a["stage"] == "code" and a["advice_id"] == out["job"]["job_id"] and a["plan"]["status"] == "preliminary"
    assert a["plan"]["ai_warning"] == WARNING and a["plan"]["some_picks_will_lose"] == SOME_PICKS_WILL_LOSE
    assert a["request"]["as_of"] == END.isoformat() and a["request"]["risk_level"] == "moderate"       # newest date; app name mapped
    assert [p["ticker"] for p in a["plan"]["picks"]] == code_picks() and a["code_plan_id"] == a["plan"]["plan_id"]
    assert all(p["price_date"] == END.isoformat() and p["price_source"] == "synthetic (realistic)" for p in a["plan"]["picks"])
    assert a["timings_s"]["code"] < 30 and a["debate_level"] == LEVEL and a["debate_horizon_days"] == H and "trading days ahead" in a["debate_note"]
    done = finish(api, out)
    f = done["advice"]
    assert done["job"]["status"] == "done" and done["job"]["progress"] == "starter advice built" and done["job"]["suggestion_id"] == f["advice_id"]
    assert f["stage"] == "final" and f["new_debates"] == 0 and f["stored_debates"] == 0 and f["debated_picks"] == []
    assert {x["ticker"] for x in f["not_debated_picks"]} == {p["ticker"] for p in f["plan"]["picks"]}
    assert all("model calls are off" in x["reason"] for x in f["not_debated_picks"]) and "no new debate could be run" in f["model_note"]
    assert f["explanation_source"] == "template" and f["explanation"].endswith(SOME_PICKS_WILL_LOSE)
    assert f["explanation_detail"]["check"]["passed"] and f["explanation_detail"]["model_error"] == "no model in this test"
    assert not banned_hits(done)


def test_a_running_job_shows_its_stage_and_the_code_answer_and_the_same_request_reuses_it(api, monkeypatch):
    gate, entered = threading.Event(), threading.Event()
    stub_pipeline(monkeypatch, gate=gate, entered=entered)
    api.holder["llm"] = FakeLLM([])
    out = post(api)
    assert entered.wait(20)
    now = api.get(f"/advise/jobs/{out['job']['job_id']}").json()
    assert now["job"]["status"] == "running" and now["job"]["stage"] == "debates" and "new debates so far 0 of at most 3" in now["job"]["progress"]
    assert now["advice"]["stage"] == "code" and now["advice"]["plan"]["picks"]
    again = post(api)
    assert again["reused"] == "running" and again["job"]["job_id"] == out["job"]["job_id"]
    assert post(api, amount_pkr=900_000)["job"]["job_id"] != out["job"]["job_id"]          # another request: its own job (queued)
    gate.set()
    assert finish(api, out)["job"]["status"] == "done"


@pytest.mark.parametrize("body, needle", [
    ({"risk_level": "reckless"}, "unknown risk level"), ({"goal": "lottery"}, "goal"), ({"horizon": "10y"}, None), ({"experience": "guru"}, None),
    ({"amount_pkr": 0}, None), ({"as_of": "2026-12-31"}, "after the newest price"), ({"as_of": "2026-12-05"}, "not a trading day"),
    ({"surprise": 1}, None)])
def test_bad_input_is_422_with_a_readable_detail(api, body, needle):
    r = api.post("/advise/starter", json={**BODY, **body})
    assert r.status_code == 422, r.text
    if needle:
        assert needle in str(r.json()["detail"])


def test_unknown_job_is_404_and_unreadable_data_is_503(api, tmp_path):
    r = api.get("/advise/jobs/nope")
    assert r.status_code == 404 and "kept in memory" in r.json()["detail"]
    s = Settings(_env_file=None, data_dir=tmp_path / "empty", database_url=f"sqlite:///{(tmp_path / 'b.db').as_posix()}", advisor_warm_on_start=False)
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    r = TestClient(app).post("/advise/starter", json=BODY)
    assert r.status_code == 503 and r.json()["detail"]


# --- step 2: the debates --------------------------------------------------------------------------------------------------------------------
def test_stored_runs_are_reused_and_no_model_is_called(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    picks = code_picks()
    runs = {t: stored(api, t) for t in picks}
    f = finish(api, post(api))["advice"]
    assert calls == [] and f["new_debates"] == 0 and f["stored_debates"] == len(picks)
    assert f["plan"]["status"] == "final" and f["plan"]["final"] and f["debated_picks"] == picks and f["not_debated_picks"] == []
    for d in f["debates"]:
        assert d["source"] == "stored" and d["run_id"] == runs[d["ticker"]].run_id and d["passed"] and d["in_plan"]
        assert d["link"] == f"/debate/{d['run_id']}" and d["level"] == LEVEL and d["horizon_days"] == H
    assert all(p["status"] == "debated" and p["debate"]["run_id"] == runs[p["ticker"]].run_id for p in f["plan"]["picks"])


def test_at_most_three_new_debates_and_stored_runs_do_not_count(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    picks = code_picks()
    for t in picks[:2]:
        stored(api, t)
    f = finish(api, post(api))["advice"]
    assert len(calls) == 3 and calls == picks[2:5] and f["new_debates"] == 3 and f["stored_debates"] == 2
    assert f["debated_picks"] == picks[:5] and f["plan"]["status"] == "preliminary"
    assert [x["ticker"] for x in f["not_debated_picks"]] == picks[5:]
    assert all("cap of 3 new debate(s) was reached (ADVISOR_STARTER_MAX_NEW_DEBATES)" in x["reason"] for x in f["not_debated_picks"])
    assert {d["ticker"]: d["source"] for d in f["debates"] if d["source"] != "none"} == {**{t: "stored" for t in picks[:2]},
                                                                                         **{t: "new" for t in picks[2:5]}}


def test_the_cap_is_a_setting(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    use_settings(api, advisor_starter_max_new_debates=1)
    f = finish(api, post(api))["advice"]
    assert len(calls) == 1 and f["new_debates"] == 1 and f["max_new_debates"] == 1


@pytest.mark.parametrize("bad, words", [
    (dict(direction="down"), "the debate's final direction is down"), (dict(contested=True), "the debate is contested"),
    (dict(abstained=True), "the debate abstained"), (dict(composite=0.3), "faithfulness composite 0.30 is below 0.4")])
def test_a_pick_that_fails_its_debate_is_swapped_for_the_next_candidate_with_the_reason(api, bad, words):
    picks = code_picks()
    bad_run = stored(api, picks[0], **bad)
    for t in picks[1:]:
        stored(api, t)
    f = finish(api, post(api))["advice"]
    final = [p["ticker"] for p in f["plan"]["picks"]]
    assert picks[0] not in final and set(picks[1:]) <= set(final)
    sw = f["swaps"][0]
    assert sw["ticker"] == picks[0] and words in sw["reason"] and sw["run_id"] == bad_run.run_id and sw["replaced_by"] in final
    rec = next(d for d in f["debates"] if d["ticker"] == picks[0])
    assert rec["passed"] is False and rec["in_plan"] is False and words in rec["problem"]
    newcomer = next(x for x in f["not_debated_picks"] if x["ticker"] == sw["replaced_by"])
    assert "model calls are off" in newcomer["reason"]                                      # no model: the newcomer stays not yet debated
    assert any(t["rule"] == "R6_DEBATE_SWAP" and picks[0] in t["tickers"] for t in f["plan"]["trace"])
    assert f"{picks[0]} was swapped out" in f["explanation"]


def test_the_replacement_is_debated_in_the_next_round_under_the_same_cap(api, monkeypatch):
    calls = stub_pipeline(monkeypatch, decide=lambda t, n: "down" if n == 1 else "up")
    api.holder["llm"] = FakeLLM([])
    picks = code_picks()
    for t in picks[1:]:
        stored(api, t)
    f = finish(api, post(api))["advice"]
    assert calls[0] == picks[0] and len(calls) == 2 and f["new_debates"] == 2                 # the swapped stock, then its replacement
    assert f["swaps"][0]["ticker"] == picks[0] and f["swaps"][0]["replaced_by"] == calls[1]
    assert f["plan"]["status"] == "final" and calls[1] in f["debated_picks"]


def test_a_code_pick_that_leaves_the_final_plan_without_a_swap_is_listed_with_its_reason():
    from app.advisor.starter_service import left_plan
    d = shared_data()
    req = StarterRequest(amount_pkr=1_000_000, risk_level="moderate", goal="balanced", horizon="1_3y", experience="beginner", as_of=END)
    code = build_starter(req, d)
    for t in code.picks:                                           # swap out each pick in turn: whatever leaves besides it must be explained
        final = build_starter(req, d, {t.ticker: DebateView(direction="down", composite=0.8, run_id="d" * 32, as_of=END)})
        gone = {p.ticker for p in code.picks} - {p.ticker for p in final.picks} - {s.ticker for s in final.swaps}
        left = left_plan(code, final)
        assert {x.ticker for x in left} == gone and all(x.reason and "built again with the debate views" in x.reason for x in left)
    assert left_plan(code, code) == []


def test_a_stored_run_made_with_a_question_or_on_other_evidence_is_not_reused(api):
    picks = code_picks()
    stored(api, picks[0], question="Will the dividend rise?")
    api.holder["key"] = lambda t, d, h: "current-hash"
    stored(api, picks[1], bundle_hash="older-hash")
    stored(api, picks[2], bundle_hash="current-hash")
    f = finish(api, post(api))["advice"]
    rec = {d["ticker"]: d for d in f["debates"]}
    assert rec[picks[0]]["source"] == "none" and "made with a question" in rec[picks[0]]["reason"]
    assert rec[picks[1]]["source"] == "none" and "made on other evidence" in rec[picks[1]]["reason"]
    assert rec[picks[2]]["source"] == "stored" and rec[picks[2]]["passed"]


def test_a_run_of_another_date_horizon_or_level_is_not_used(api):
    picks = code_picks()
    stored(api, picks[0], as_of=date(2026, 12, 7))
    stored(api, picks[1], h=2)
    stored(api, picks[2], level="L0")
    f = finish(api, post(api))["advice"]
    assert f["stored_debates"] == 0 and f["debated_picks"] == []


def test_a_model_that_stops_fails_the_job_but_keeps_the_advice(api, monkeypatch):
    calls = stub_pipeline(monkeypatch, decide=lambda t, n: "up" if n == 1 else "quota")
    api.holder["llm"] = FakeLLM([])
    out = post(api)
    done = finish(api, out)
    j, f = done["job"], done["advice"]
    assert j["status"] == "failed" and j["error_kind"] == "quota_exhausted" and j["resets_at"] and "daily quota" in j["error"]
    assert j["suggestion_id"] == out["job"]["job_id"] and f["stage"] == "final" and len(calls) == 2
    assert f["new_debates"] == 2 and f["debated_picks"] == [calls[0]] and "stopped" in f["model_note"]


# --- step 3: the explanation --------------------------------------------------------------------------------------------------------------
def _reply_from_plan(user_prompt: str, extra: str = "") -> ExplanationReply:
    import re
    first = re.search(r"PICK (\S+) \(.*?\): (\d+) lots, ([\d.,]+) % of the amount", user_prompt)
    sid = re.search(r"scorecard (\S+-SCORE-\d{4}-\d{2}-\d{2})", user_prompt).group(1)
    return ExplanationReply(text=f"The plan puts {first.group(3)} % of the amount in {first.group(1)}. Some picks will lose money.{extra}",
                            cited_ids=[sid])


def test_a_model_explanation_that_passes_the_check_is_used(api):
    llm = FakeLLM([lambda system, user, schema: _reply_from_plan(user)])
    api.holder["explain"] = (llm, "")
    f = finish(api, post(api))["advice"]
    assert f["explanation_source"] == "model" and "% of the amount in" in f["explanation"]
    det = f["explanation_detail"]
    assert det["check"]["passed"] and det["check"]["numbers_checked"] >= 1 and det["provider"] == "fake" and len(llm.calls) == 1
    system, user, schema = llm.calls[0]
    assert "Use ONLY the numbers, dates and ids in FACTS" in system and "PICK " in user and "SCORE-2026-12-08" in user
    assert schema is ExplanationReply


@pytest.mark.parametrize("extra, problem", [
    (" It made 37.5 % last year.", "number(s) not in the plan: 37.5"), (" See OGDC-ANN-2026-10-01-a1.", "id(s) not in the plan"),
    (" On 2026-12-31 it will rise.", "date(s) not in the plan"), (" A guaranteed winner.", "banned wording")])
def test_a_model_explanation_that_fails_the_check_falls_back_to_the_template(api, extra, problem):
    api.holder["explain"] = (FakeLLM([lambda system, user, schema: _reply_from_plan(user, extra)]), "")
    f = finish(api, post(api))["advice"]
    det = f["explanation_detail"]
    assert f["explanation_source"] == "template" and det["check"]["passed"] and not det["model_check"]["passed"]
    assert any(problem in p for p in det["model_check"]["problems"]) and "failed the check" in det["note"]


def test_a_failed_model_call_falls_back_to_the_template(api):
    api.holder["explain"] = (FakeLLM([LLMUnavailable("the model server is not reachable")]), "")
    f = finish(api, post(api))["advice"]
    assert f["explanation_source"] == "template" and "the model call failed" in f["explanation_detail"]["model_error"]


# --- no look-ahead ---------------------------------------------------------------------------------------------------------------------------
def test_prices_after_as_of_change_nothing(api):
    s = Settings(_env_file=None)
    fr = realistic_frames(40, 600, seed=7)
    as_of = fr["R00"]["date"].iloc[-11]
    a = make_data(s, frames=fr)
    later = {t: f.copy() for t, f in fr.items()}
    for f in later.values():
        f.loc[f["date"] > as_of, ["open", "high", "low", "close"]] *= 3.0
    b = make_data(s, frames=later)
    plans = []
    for d in (a, b):
        api.holder["data"] = d
        f = finish(api, post(api, as_of=as_of.isoformat()))["advice"]
        assert f["request"]["as_of"] == as_of.isoformat() and all(p["price_date"] == as_of.isoformat() for p in f["plan"]["picks"])
        plans.append((f["code_plan_id"], f["plan"]["plan_id"], f["explanation"]))
    assert plans[0] == plans[1]


def test_a_debate_dated_after_as_of_is_never_used(api):
    picks = code_picks()
    as_of = date(2026, 12, 7)
    stored(api, picks[0], as_of=END)                               # a run of the newest day must not reach a plan as of the day before
    f = finish(api, post(api, as_of=as_of.isoformat()))["advice"]
    assert f["stored_debates"] == 0 and all(d["source"] == "none" for d in f["debates"])


# --- step 0: the warm-up ------------------------------------------------------------------------------------------------------------------
def test_after_the_warm_up_the_first_plan_computes_no_indicator(monkeypatch):
    d = make_data(Settings(_env_file=None))
    out = d.warm(END)
    assert out["as_of"] == END.isoformat() and out["stocks"] == len(d.scorebook(END).universe) and out["seconds"] >= 0
    calls = {"n": 0}
    real = market_mod.compute_indicators

    def counting(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(market_mod, "compute_indicators", counting)
    req = StarterRequest(amount_pkr=1_000_000, risk_level="moderate", goal="balanced", horizon="1_3y", experience="beginner", as_of=END)
    build_starter(req, d)
    assert calls["n"] == 0


def test_the_api_warms_the_newest_as_of_in_the_background(tmp_path):
    from tests.mizan_bridge_helpers import LAST_PRICE, bsettings, write_mizan_snapshot

    write_mizan_snapshot(tmp_path / "snaps", "warm")
    s = bsettings(tmp_path, tmp_path / "snaps", mizan_snapshot_name="warm")
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    with TestClient(app) as c:                                     # the lifespan runs: the warm-up starts in a thread
        wait_for_warm(app, 60)
        st = c.get("/advise/status").json()
    w = st["warm_up"]
    assert w["status"] == "done" and w["as_of"] == LAST_PRICE.isoformat() and w["stocks"] == 2 and w["price_source"] == "mizan:warm price items"
    assert st["warning"] == WARNING


def test_a_failed_warm_up_never_stops_the_api(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path / "nothing", database_url=f"sqlite:///{(tmp_path / 'w.db').as_posix()}")
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    with TestClient(app) as c:
        wait_for_warm(app, 60)
        assert c.get("/health").status_code == 200
        w = c.get("/advise/status").json()["warm_up"]
    assert w["status"] == "failed" and w["error"]
    assert warm_advisor(app, s).status == "failed"                 # called again directly: still no exception


def test_the_warm_up_can_be_switched_off(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, advisor_warm_on_start=False)
    app = create_app(s)
    assert start_warm(app, s) is None and app.state.__dict__.get("advisor_warm_event") is None
    wait_for_warm(app, 0.01)                                       # nothing to wait for


# --- step 4: the Flutter fixtures ---------------------------------------------------------------------------------------------------------
def test_the_flutter_fixtures_are_recorded_from_the_real_service(tmp_path):
    import json

    from tests.advisor_fixtures import ADVISOR_FUTURE_ID
    from tests.record_flutter_samples import record_advisor

    cases = record_advisor(tmp_path)
    assert set(cases) == {"advise_status", "advise_status_warm", "starter_started", "starter_running", "starter_finished", "starter_template_fallback",
                          "starter_failed", "starter_bad_input", "starter_as_of_after_data", "starter_unknown_job"}
    files = {c: json.loads((tmp_path / f"{c}.json").read_text(encoding="utf-8")) for c in cases}
    for c, f in files.items():
        assert {"case", "method", "path", "request", "status", "body"} <= set(f) and ADVISOR_FUTURE_ID not in json.dumps(f)
        assert not banned_hits(f["body"])
        if f["status"] == 200:
            assert f["body"]["warning"] == WARNING
    assert files["starter_started"]["body"]["advice"]["stage"] == "code" and files["starter_running"]["body"]["job"]["status"] == "running"
    fin = files["starter_finished"]["body"]["advice"]
    assert fin["explanation_source"] == "model" and fin["swaps"] and fin["stored_debates"] >= 1
    assert files["starter_template_fallback"]["body"]["advice"]["explanation_source"] == "template"
    assert files["starter_failed"]["body"]["job"]["status"] == "failed" and files["starter_unknown_job"]["status"] == 404
    assert files["advise_status_warm"]["body"]["warm_up"]["status"] == "done"
