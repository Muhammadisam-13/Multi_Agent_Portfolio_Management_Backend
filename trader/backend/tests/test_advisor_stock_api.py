"""Advisor B4b (D50): POST /advise/stock and GET /advise/jobs/{id}: the options from code at once, the job that debates the stock and its candidates
(stored runs first with /suggest's reuse rule, L2, at most ADVISOR_STOCK_MAX_NEW_DEBATES new ones, the stock included), the options again with the
views, the counterfactual, the checked explanation and its template fallback, seconds per stage, the errors and no look-ahead.
Synthetic prices; FakeLLM and a stubbed debate pipeline only; no network."""

import logging
from datetime import date

import pytest

from app.advisor.explain import ExplanationReply, check
from app.advisor.starter_schemas import SOME_PICKS_WILL_LOSE
from app.advisor.stock import build_stock
from app.advisor.stock_explain import stock_facts, stock_template
from app.advisor.stock_schemas import StockRequest
from app.core.config import Settings
from app.llm import FakeLLM
from app.llm.base import LLMUnavailable
from app.portfolio.wording import banned_hits
from tests.advisor_fixtures import END, realistic_frames
from tests.test_advisor_starter_api import api, finish, make_data, shared_data, stored, stub_pipeline, use_settings  # noqa: F401 (api: fixture)

WARNING = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."
X = "R03"
HOLD = [{"ticker": "R03", "lots": 800, "avg_cost_pkr": 100.0}, {"ticker": "R10", "lots": 500, "avg_cost_pkr": 50.0},
        {"ticker": "R30", "lots": 300, "avg_cost_pkr": 80.0}]
BODY = {"ticker": X, "horizon": "1_3y", "risk_level": "Balanced", "goal": "balanced", "holdings": HOLD, "cash_pkr": 50_000, "new_cash_pkr": 100_000}
H, LEVEL = 5, "L2"


def post(api, **body):
    r = api.post("/advise/stock", json={**BODY, **body})
    assert r.status_code == 200, r.text
    return r.json()


def code_plan(**body):
    b = {**BODY, **body}
    return build_stock(StockRequest(ticker=b["ticker"], as_of=END, horizon=b["horizon"], risk_level=b["risk_level"], goal=b["goal"],
                                    holdings=b["holdings"], cash_pkr=b["cash_pkr"], new_cash_pkr=b["new_cash_pkr"]), shared_data())


def store(api, t, **kw):
    return stored(api, t, level=LEVEL, h=H, **kw)


def debatable():
    return sorted(shared_data().universe.tickers())


# --- the route ------------------------------------------------------------------------------------------------------------------------------
def test_post_answers_from_code_at_once_and_the_job_finishes_without_a_model(api):
    out = post(api)
    a = out["advice"]
    assert out["warning"] == WARNING and out["job"]["kind"] == "stock" and a["kind"] == "stock" and a["stage"] == "code"
    assert a["plan"]["status"] == "preliminary" and a["plan"]["to_debate"][0] == X and a["request"]["risk_level"] == "moderate"
    assert a["plan"]["ai_warning"] == WARNING and a["plan"]["some_picks_will_lose"] == SOME_PICKS_WILL_LOSE
    assert a["debate_level"] == LEVEL and a["debate_horizon_days"] == H and "trading days ahead" in a["debate_note"]
    assert {"position_s", "candidates_s", "options_s", "counterfactual_s", "code"} <= set(a["timings_s"])
    done = finish(api, out)
    f = done["advice"]
    assert done["job"]["status"] == "done" and done["job"]["progress"] == "stock advice built" and f["stage"] == "final"
    assert f["new_debates"] == 0 and f["stored_debates"] == 0 and "no new debate could be run" in f["model_note"]
    assert f["plan"]["debate"]["row"] == "weak" and all(d["source"] == "none" for d in f["debates"]) and f["debates"][0]["ticker"] == X
    assert f["explanation_source"] == "template" and f["explanation"].endswith(SOME_PICKS_WILL_LOSE)
    assert f["explanation_detail"]["check"]["passed"]
    assert {"debates_and_rebuild", "explanation"} <= set(f["timings_s"])
    assert not banned_hits(done)


def test_stored_runs_are_reused_at_l2_and_no_model_is_called(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    runs = {t: store(api, t) for t in debatable()}
    f = finish(api, post(api))["advice"]
    assert calls == [] and f["new_debates"] == 0 and f["plan"]["status"] == "final" and f["plan"]["to_debate"] == []
    assert f["plan"]["debate"]["row"] == "up_confident" and f["plan"]["debate"]["view"]["run_id"] == runs[X].run_id
    rx = f["debates"][0]
    assert rx["ticker"] == X and rx["source"] == "stored" and rx["level"] == LEVEL and "row up_confident" in rx["reason"] and rx["passed"] is None
    offered = [c["ticker"] for c in f["plan"]["candidates"] if c["status"] == "offered"]
    assert offered and f["stored_debates"] == 1 + len(offered)
    assert {d["ticker"] for d in f["debates"] if d["in_plan"]} == {X, *offered}


def test_a_risk_override_changes_sizes_but_makes_no_extra_model_call_when_runs_are_stored(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    for t in debatable():
        store(api, t, direction="down" if t == X else "up")
    trims = {}
    for lv in ("Conservative", "Balanced", "Growth"):
        f = finish(api, post(api, risk_level=lv))["advice"]
        assert f["plan"]["debate"]["row"] == "down_confident" and f["new_debates"] == 0
        sell_half = next(o for o in f["plan"]["options"] if o["kind"] == "sell_half_move")
        exit_ = next(o for o in f["plan"]["options"] if o["kind"] == "exit_split")
        trims[lv] = ([t["shares"] for t in exit_["trades"] if t["side"] == "buy"], f["plan"]["risk_level"], sell_half["available"])
    assert calls == []                                                   # no model call for any of the three
    assert [v[1] for v in trims.values()] == ["conservative", "moderate", "aggressive"]
    assert len({tuple(v[0]) for v in trims.values()}) > 1                # the sizes differ by level


def test_at_most_three_new_debates_the_stock_first(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    use_settings(api, advisor_stock_max_new_debates=2)
    f = finish(api, post(api))["advice"]
    assert calls[0] == X and len(calls) == 2 and f["new_debates"] == 2 and f["max_new_debates"] == 2
    waiting = [d for d in f["debates"] if d["source"] == "none"]
    assert waiting and all("ADVISOR_STOCK_MAX_NEW_DEBATES" in d["reason"] for d in waiting)
    assert f["plan"]["status"] == "preliminary"
    use_settings(api, advisor_stock_max_new_debates=3)
    calls.clear()
    g = finish(api, post(api, as_of="2026-12-07"))["advice"]        # another day: the first request's new runs are stored for END only
    assert calls[0] == X and len(calls) == 3 and g["new_debates"] == 3 and g["plan"]["status"] == "final"


def test_a_candidate_whose_debate_fails_is_not_offered_and_the_next_one_is_debated(api, monkeypatch):
    first = code_plan()
    c0 = first.to_debate[1]
    calls = stub_pipeline(monkeypatch, decide=lambda t, n: "down" if t in (X, c0) else "up")
    api.holder["llm"] = FakeLLM([])
    use_settings(api, advisor_stock_max_new_debates=5)
    f = finish(api, post(api))["advice"]
    cand = {c["ticker"]: c for c in f["plan"]["candidates"]}
    assert cand[c0]["status"] == "rejected" and "final direction is down" in cand[c0]["reason"]
    later = [t for t in calls if t not in first.to_debate]
    assert later and cand[later[0]]["status"] == "offered"               # the next candidate, debated in the next round
    assert f["plan"]["debate"]["row"] == "down_confident"
    assert any(x["ticker"] == c0 and "rejected" in x["reason"] for x in f["left_candidates"])
    for o in f["plan"]["options"]:
        assert c0 not in {t["ticker"] for t in o["trades"]}


def test_a_stored_run_made_with_a_question_on_other_evidence_or_at_l1_is_not_reused(api):
    store(api, X, question="Will the dividend rise?")
    f = finish(api, post(api))["advice"]
    assert f["debates"][0]["source"] == "none" and "made with a question" in f["debates"][0]["reason"]
    api.holder["key"] = lambda t, d, h: "current-hash"
    store(api, X, bundle_hash="older-hash")
    g = finish(api, post(api, new_cash_pkr=1))["advice"]
    assert g["debates"][0]["source"] == "none" and "made on other evidence" in g["debates"][0]["reason"]
    stored(api, X, level="L1", h=H, bundle_hash="current-hash")
    h = finish(api, post(api, new_cash_pkr=2))["advice"]
    assert h["debates"][0]["source"] == "none"
    store(api, X, bundle_hash="current-hash")
    k = finish(api, post(api, new_cash_pkr=3))["advice"]
    assert k["debates"][0]["source"] == "stored"


def test_the_counterfactual_is_stored_and_the_recommendation_change_is_recorded(api):
    for t in debatable():
        store(api, t, direction="down" if t == X else "up")
    out = post(api)
    f = finish(api, out)["advice"]
    cf = f["plan"]["counterfactual"]
    rec = next((o["kind"] for o in f["plan"]["options"] if o["recommended"]), None)
    assert cf["recommended"] == rec and cf["removed"]["row"] == "weak" and cf["flipped"]["row"] == "up_confident"
    assert cf["depends_on_debate"] == (cf["removed"]["changed"] or cf["flipped"]["changed"])
    assert f["code_recommended"] == out["advice"]["code_recommended"] and f["recommendation_changed"] == (rec != f["code_recommended"])


def test_seconds_per_stage_are_logged(api, caplog):
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        f = finish(api, post(api))["advice"]
    assert any("advisor stock" in r.getMessage() and "seconds per stage" in r.getMessage() for r in caplog.records)
    assert all(v >= 0 for v in f["timings_s"].values())


def test_a_model_that_stops_fails_the_job_but_keeps_the_advice(api, monkeypatch):
    calls = stub_pipeline(monkeypatch, decide=lambda t, n: "up" if n == 1 else "quota")
    api.holder["llm"] = FakeLLM([])
    done = finish(api, post(api))
    j, f = done["job"], done["advice"]
    assert j["status"] == "failed" and j["error_kind"] == "quota_exhausted" and f["stage"] == "final" and len(calls) == 2
    assert "stopped" in f["model_note"] and f["explanation_source"] == "template"


# --- the explanation ----------------------------------------------------------------------------------------------------------------------
def test_a_model_explanation_that_passes_the_check_is_used_and_one_that_fails_falls_back(api):
    import re

    def good(system, user, schema):
        sid = re.search(r"scorecard (\S+-SCORE-\d{4}-\d{2}-\d{2})", user).group(1)
        eq = re.search(r"equity PKR ([\d.,]+)", user).group(1)
        return ExplanationReply(text=f"Your equity is PKR {eq}. Some picks will lose money.", cited_ids=[sid])

    llm = FakeLLM([good])
    api.holder["explain"] = (llm, "")
    f = finish(api, post(api))["advice"]
    assert f["explanation_source"] == "model" and f["explanation_detail"]["check"]["passed"] and len(llm.calls) == 1
    system, user, schema = llm.calls[0]
    assert "options for one stock" in system and "QUESTION:" in user and "OPTION keep" in user and "COUNTERFACTUAL:" in user
    api.holder["explain"] = (FakeLLM([lambda system, user, schema: ExplanationReply(text="It made 37.5 % last year.", cited_ids=[])]), "")
    g = finish(api, post(api, new_cash_pkr=1))["advice"]
    assert g["explanation_source"] == "template" and "37.5" in " ".join(g["explanation_detail"]["model_check"]["problems"])
    api.holder["explain"] = (FakeLLM([LLMUnavailable("down")]), "")
    h = finish(api, post(api, new_cash_pkr=2))["advice"]
    assert h["explanation_source"] == "template" and "the model call failed" in h["explanation_detail"]["model_error"]


@pytest.mark.parametrize("x_dir, hold", [(None, HOLD), ("down", HOLD), ("up", HOLD), ("up", [{**HOLD[0], "lots": 50}] + HOLD[1:]),
                                          ("down", HOLD[1:])])
def test_the_template_passes_its_own_check_for_every_kind_of_advice(x_dir, hold):
    from app.advisor.starter_schemas import DebateView
    d = shared_data()
    r = StockRequest(ticker=X, as_of=END, horizon="1_3y", risk_level="moderate", goal="balanced", holdings=hold, cash_pkr=50_000, new_cash_pkr=100_000)
    first = build_stock(r, d)
    views = {t: DebateView(direction="up", confidence=0.8, composite=0.7, run_id=f"{i:032x}", as_of=END) for i, t in enumerate(first.to_debate)}
    if x_dir:
        views[X] = DebateView(direction=x_dir, confidence=0.8, composite=0.7, run_id="f" * 32, as_of=END)
    else:
        views.pop(X, None)
    for p in (first, build_stock(r, d, views)):
        text, ids = stock_template(p)
        res = check(text, ids, stock_facts(p), max(120, len(text.split())))
        assert res.passed, res.problems
        assert text.endswith(SOME_PICKS_WILL_LOSE) and not banned_hits(text)


# --- errors and no look-ahead ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("body, needle", [
    ({"risk_level": "reckless"}, "unknown risk level"), ({"goal": "lottery"}, "goal"), ({"horizon": "10y"}, None),
    ({"holdings": HOLD + [HOLD[0]]}, "repeated"), ({"holdings": HOLD + [{"ticker": "ZZZZ", "lots": 1, "avg_cost_pkr": 1}]}, "cannot be valued"),
    ({"ticker": "ZZZZ"}, "no price"), ({"as_of": "2026-12-31"}, "after the newest price"), ({"as_of": "2026-12-05"}, "not a trading day"),
    ({"holdings": [], "cash_pkr": 0, "new_cash_pkr": 0}, "nothing to advise on"), ({"cash_pkr": -1}, None), ({"surprise": 1}, None)])
def test_bad_input_is_422_with_a_readable_detail(api, body, needle):
    r = api.post("/advise/stock", json={**BODY, **body})
    assert r.status_code == 422, r.text
    if needle:
        assert needle in str(r.json()["detail"])


def test_unreadable_data_is_503(tmp_path):
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import create_app
    s = Settings(_env_file=None, data_dir=tmp_path / "empty", database_url=f"sqlite:///{(tmp_path / 'b.db').as_posix()}", advisor_warm_on_start=False)
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    r = TestClient(app).post("/advise/stock", json=BODY)
    assert r.status_code == 503 and r.json()["detail"]


def test_prices_after_as_of_change_nothing(api):
    s = Settings(_env_file=None)
    fr = realistic_frames(40, 600, seed=7)
    as_of = fr["R00"]["date"].iloc[-11]
    later = {t: f.copy() for t, f in fr.items()}
    for f in later.values():
        f.loc[f["date"] > as_of, ["open", "high", "low", "close"]] *= 3.0
    out = []
    for frames in (fr, later):
        api.holder["data"] = make_data(s, frames=frames)
        f = finish(api, post(api, as_of=as_of.isoformat()))["advice"]
        assert all(h["price_date"] <= as_of.isoformat() for h in f["plan"]["holdings"])
        out.append((f["code_plan_id"], f["plan"]["plan_id"], f["explanation"]))
    assert out[0] == out[1]


def test_a_debate_dated_after_as_of_is_never_used(api):
    store(api, X, as_of=END)
    f = finish(api, post(api, as_of=date(2026, 12, 7).isoformat()))["advice"]
    assert f["stored_debates"] == 0 and f["plan"]["debate"]["view"] is None


def test_starter_and_stock_jobs_share_the_job_route(api):
    out = post(api)
    st = api.post("/advise/starter", json={"amount_pkr": 1_000_000, "risk_level": "Balanced", "goal": "balanced", "horizon": "1_3y",
                                           "experience": "beginner"})
    assert st.status_code == 200
    assert finish(api, out)["advice"]["kind"] == "stock" and finish(api, st.json())["advice"]["kind"] == "starter"


# --- the Flutter fixtures -------------------------------------------------------------------------------------------------------------------
def test_the_flutter_fixtures_are_recorded_from_the_real_service(tmp_path):
    import json

    from tests.advisor_fixtures import ADVISOR_FUTURE_ID
    from tests.record_flutter_samples import record_advisor_stock

    cases = record_advisor_stock(tmp_path)
    assert set(cases) == {"stock_started", "stock_running", "stock_finished_down", "stock_finished_weak", "stock_risk_override",
                          "stock_template_fallback", "stock_failed", "stock_bad_input", "stock_not_held"}
    files = {c: json.loads((tmp_path / f"{c}.json").read_text(encoding="utf-8")) for c in cases}
    for c, f in files.items():
        assert {"case", "method", "path", "request", "status", "body"} <= set(f) and ADVISOR_FUTURE_ID not in json.dumps(f)
        assert not banned_hits(f["body"])
        if f["status"] == 200:
            assert f["body"]["warning"] == WARNING and f["body"]["advice"]["kind"] == "stock"
    down = files["stock_finished_down"]["body"]["advice"]
    assert down["plan"]["debate"]["row"] == "down_confident" and down["explanation_source"] == "model" and down["stored_debates"] >= 1
    assert files["stock_risk_override"]["body"]["advice"]["new_debates"] == 0
    assert files["stock_template_fallback"]["body"]["advice"]["explanation_source"] == "template"
    assert files["stock_failed"]["body"]["job"]["status"] == "failed" and files["stock_bad_input"]["status"] == 422
