"""Advisor B5b (D52): POST /advise/portfolio, POST /advise/portfolio/{id}/check and GET /advise/jobs/{id}: the intake questions with no job and no
model call, the review from code at once, the job (the holdings' stored runs, the trades' debates largest first with stored runs first and at most K
new ones, the review again, the counterfactual, the checked explanation and its template fallback), "check these too", seconds per stage, the
errors and no look-ahead. Synthetic prices; FakeLLM and a stubbed debate pipeline only; no network."""

import logging
from datetime import date

import pytest

from app.advisor.explain import ExplanationReply, check
from app.advisor.portfolio import build_portfolio
from app.advisor.portfolio_explain import portfolio_facts, portfolio_template
from app.advisor.portfolio_schemas import PortfolioRequest
from app.advisor.starter_schemas import SOME_PICKS_WILL_LOSE, DebateView
from app.core.config import Settings
from app.llm import FakeLLM
from app.llm.base import LLMUnavailable
from app.portfolio.wording import banned_hits
from tests.advisor_fixtures import END, realistic_frames
from tests.test_advisor_portfolio import make_data as make_pdata
from tests.test_advisor_starter_api import api, finish, shared_data, stored, stub_pipeline, use_settings  # noqa: F401 (api: fixture)

WARNING = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."
HOLD = [{"ticker": "R03", "lots": 800, "avg_cost_pkr": 100.0}, {"ticker": "R10", "lots": 500, "avg_cost_pkr": 50.0},
        {"ticker": "R30", "lots": 300, "avg_cost_pkr": 80.0}]
BODY = {"horizon": "1_3y", "risk_level": "Balanced", "goal": "balanced", "holdings": HOLD, "cash_pkr": 50_000, "new_cash_pkr": 500_000}
H, LEVEL = 5, "L2"


def post(api, **body):
    r = api.post("/advise/portfolio", json={**BODY, **body})
    assert r.status_code == 200, r.text
    return r.json()


def store(api, t, **kw):
    return stored(api, t, level=LEVEL, h=H, **kw)


def debatable():
    return sorted(shared_data().universe.tickers())


def code_plan(data=None, **body):
    b = {**BODY, **body}
    return build_portfolio(PortfolioRequest(as_of=END, horizon=b["horizon"], risk_level=b["risk_level"], goal=b["goal"], holdings=b["holdings"],
                                            cash_pkr=b["cash_pkr"], new_cash_pkr=b["new_cash_pkr"]), data or shared_data())


_BIG: dict = {}


def big_data():
    """80 stocks, R00-R39 debatable: room for 50 holdings."""
    if "d" not in _BIG:
        d = make_pdata(Settings(_env_file=None), realistic_frames(80, 600, seed=7), n_debatable=40)
        d.warm(END)
        _BIG["d"] = d
    return _BIG["d"]


# --- intake -------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("drop, missing", [(("risk_level",), ["risk_level"]), (("goal", "horizon"), ["goal", "horizon"]),
                                           (("holdings", "cash_pkr", "new_cash_pkr"), ["holdings_or_cash"])])
def test_a_missing_intake_field_returns_the_questions_with_no_job_and_no_model_call(api, monkeypatch, drop, missing):
    calls = stub_pipeline(monkeypatch)
    llm = FakeLLM([])
    api.holder["llm"] = llm
    api.holder["explain"] = (FakeLLM([]), "")
    r = api.post("/advise/portfolio", json={k: v for k, v in BODY.items() if k not in drop})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["needs_intake"] is True and out["missing"] == missing and out["warning"] == WARNING
    assert [q["field"] for q in out["questions"]] == [("holdings" if m == "holdings_or_cash" else m) for m in missing]
    assert "job" not in out and calls == [] and llm.calls == [] and api.holder["explain"][0].calls == []
    assert not api.app.state.__dict__.get("advice_jobs") or not api.app.state.advice_jobs._jobs


# --- the route ------------------------------------------------------------------------------------------------------------------------------
def test_post_answers_from_code_at_once_and_the_job_finishes_without_a_model(api):
    out = post(api)
    a = out["advice"]
    assert out["warning"] == WARNING and out["job"]["kind"] == "portfolio" and a["kind"] == "portfolio" and a["stage"] == "code"
    assert a["plan"]["status"] == "preliminary" and a["plan"]["to_debate"] and a["not_yet_checked"] == a["plan"]["to_debate"]
    assert a["request"]["risk_level"] == "moderate" and a["k"] == 3 and a["k_name"] == "ADVISOR_PORTFOLIO_K_INTERACTIVE"
    assert a["plan"]["ai_warning"] == WARNING and a["plan"]["some_picks_will_lose"] == SOME_PICKS_WILL_LOSE
    assert a["debate_level"] == LEVEL and a["debate_horizon_days"] == H and {"t0_s", "candidates_s", "code"} <= set(a["timings_s"])
    done = finish(api, out)
    f = done["advice"]
    assert done["job"]["status"] == "done" and f["stage"] == "final" and f["new_debates"] == 0 and "no new debate could be run" in f["model_note"]
    assert f["plan"]["status"] == "preliminary" and f["not_yet_checked"] == f["plan"]["to_debate"]
    for c in f["plan"]["candidates"]:
        assert not [t for t in c["trades"] if t["side"] == "buy"]                 # nothing bought without a debate
    assert f["explanation_source"] == "template" and f["explanation"].endswith(SOME_PICKS_WILL_LOSE) and f["explanation_detail"]["check"]["passed"]
    assert {"holding_debates", "debates_and_rebuild", "explanation"} <= set(f["timings_s"])
    assert not banned_hits(done)


def test_stored_runs_are_used_for_holdings_and_trades_and_no_model_is_called(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    runs = {t: store(api, t, direction="down" if t == "R10" else "up") for t in debatable()}
    f = finish(api, post(api))["advice"]
    assert calls == [] and f["new_debates"] == 0 and f["plan"]["status"] == "final" and f["not_yet_checked"] == []
    hd = {d["ticker"]: d for d in f["holding_debates"]}
    assert set(hd) == {"R03", "R10"} and hd["R10"]["source"] == "stored" and hd["R10"]["run_id"] == runs["R10"].run_id    # R30 cannot be debated
    r10 = next(h for h in f["plan"]["holdings"] if h["ticker"] == "R10")
    assert r10["debate_row"] == "down_confident"
    bal = next(c for c in f["plan"]["candidates"] if c["kind"] == "balanced")
    assert any(t["ticker"] == "R10" and t["rule"] == "P3_DEBATE_SELL" for t in bal["trades"]) and runs["R10"].run_id in bal["debate_ids"]
    bought = {t["ticker"] for c in f["plan"]["candidates"] for t in c["trades"] if t["side"] == "buy"}
    assert bought and all(runs[t].run_id in d["debate_ids"] for d in f["plan"]["candidates"] for t in bought
                          if t in {x["ticker"] for x in d["trades"] if x["side"] == "buy"})
    assert f["stored_debates"] >= 2 + len(bought)


def test_a_holding_is_never_debated_anew(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    use_settings(api, advisor_portfolio_k_interactive=8)
    f = finish(api, post(api))["advice"]
    assert calls and not set(calls) & {h["ticker"] for h in HOLD}
    assert all(d["source"] == "none" and "not debated anew" in d["reason"] for d in f["holding_debates"])


@pytest.mark.parametrize("k", [0, 1, 2, 3])
def test_at_most_k_new_debates_largest_trade_first_and_the_rest_not_yet_checked(api, monkeypatch, k):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    use_settings(api, advisor_portfolio_k_interactive=k)
    out = post(api)
    f = finish(api, out)["advice"]
    first = out["advice"]["plan"]["to_debate"]
    assert len(calls) == f["new_debates"] <= k and calls == first[:len(calls)]
    if k < len(first):
        assert f["not_yet_checked"] and f["plan"]["status"] == "preliminary"
        waiting = [d for d in f["debates"] if d["source"] == "none"]
        assert all("ADVISOR_PORTFOLIO_K_INTERACTIVE" in d["reason"] for d in waiting)
        for c in f["plan"]["candidates"]:
            assert not {t["ticker"] for t in c["trades"]} & set(f["not_yet_checked"])        # left out of the portfolio shown
            assert {p["ticker"] for p in c["pending_trades"]} <= set(f["not_yet_checked"])


def test_a_deep_review_uses_the_deep_cap(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    use_settings(api, advisor_portfolio_k_interactive=1, advisor_portfolio_k_deep=8)
    f = finish(api, post(api, review="deep"))["advice"]
    assert f["k"] == 8 and f["k_name"] == "ADVISOR_PORTFOLIO_K_DEEP" and 1 < len(calls) <= 8 and f["not_yet_checked"] == []


def test_check_these_too_debates_the_rest_with_the_deep_cap(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    use_settings(api, advisor_portfolio_k_interactive=1, advisor_portfolio_k_deep=8)
    out = post(api)
    f = finish(api, out)["advice"]
    assert len(calls) == 1 and f["not_yet_checked"]
    rest = list(f["not_yet_checked"])
    r = api.post(f"/advise/portfolio/{out['job']['job_id']}/check", json={})
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["job"]["kind"] == "portfolio_check" and c["job"]["job_id"] != out["job"]["job_id"]
    g = finish(api, c)["advice"]
    assert g["checks"] == 1 and g["k_name"] == "ADVISOR_PORTFOLIO_K_DEEP" and g["not_yet_checked"] == [] and g["plan"]["status"] == "final"
    assert calls[1:1 + len(rest)] == rest and calls.count(calls[0]) == 1      # the first trade's run is reused, not debated again
    assert g["new_debates"] == len(calls) - 1 and g["code_plan_id"] == f["code_plan_id"]
    again = api.post(f"/advise/portfolio/{c['job']['job_id']}/check", json={})
    assert again.status_code == 409 and "nothing left to debate" in again.json()["detail"]


def test_check_errors(api):
    assert api.post("/advise/portfolio/nope/check", json={}).status_code == 404
    st = api.post("/advise/stock", json={"ticker": "R03", "horizon": "1_3y", "risk_level": "Balanced", "goal": "balanced",
                                          "new_cash_pkr": 100_000})
    assert st.status_code == 200, st.text
    finish(api, st.json())
    r = api.post(f"/advise/portfolio/{st.json()['job']['job_id']}/check", json={})
    assert r.status_code == 409 and "only a portfolio review" in r.json()["detail"]


def test_five_and_fifty_holdings_need_the_same_number_of_new_debates(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    api.holder["data"] = big_data()
    five = [{"ticker": f"R{i:02d}", "lots": 300, "avg_cost_pkr": 50.0} for i in range(10, 15)]
    fifty = [{"ticker": f"R{i:02d}", "lots": 300, "avg_cost_pkr": 50.0} for i in range(10, 60)]
    n = {}
    for name, hold, day in (("five", five, END), ("fifty", fifty, date(2026, 12, 7))):    # another day: no run of the first is reused
        calls.clear()
        f = finish(api, post(api, holdings=hold, new_cash_pkr=5_000_000, as_of=day.isoformat()))["advice"]
        n[name] = (len(calls), f["new_debates"], f["timings_s"])
        assert len(f["plan"]["holdings"]) == len(hold)
    assert n["five"][0] == n["fifty"][0] == n["five"][1] == n["fifty"][1] == 3            # K, whatever the number of holdings
    assert n["fifty"][2]["code"] < 20


def test_a_risk_override_changes_sizes_but_makes_no_extra_model_call_when_runs_are_stored(api, monkeypatch):
    calls = stub_pipeline(monkeypatch)
    api.holder["llm"] = FakeLLM([])
    for t in debatable():
        store(api, t, direction="down" if t == "R10" else "up")
    sizes = {}
    for lv in ("Conservative", "Balanced", "Growth"):
        f = finish(api, post(api, risk_level=lv))["advice"]
        assert f["new_debates"] == 0 and f["plan"]["status"] == "final"
        sizes[lv] = tuple(sorted((t["ticker"], t["side"], t["shares"]) for c in f["plan"]["candidates"] for t in c["trades"]))
    assert calls == [] and len(set(sizes.values())) == 3


def test_a_debate_whose_trade_fails_is_not_bought_and_the_next_is_debated(api, monkeypatch):
    first = code_plan()
    c0 = first.to_debate[0]
    calls = stub_pipeline(monkeypatch, decide=lambda t, n: "down" if t == c0 else "up")
    api.holder["llm"] = FakeLLM([])
    use_settings(api, advisor_portfolio_k_interactive=6)
    f = finish(api, post(api))["advice"]
    assert calls[0] == c0 and len(calls) >= 2
    for c in f["plan"]["candidates"]:
        assert c0 not in {t["ticker"] for t in c["trades"]}
    assert any(x["ticker"] == c0 and "rejected" in x["reason"] for x in f["left_trades"])
    d0 = next(d for d in f["debates"] if d["ticker"] == c0)
    assert d0["passed"] is False and "final direction is down" in d0["problem"]


def test_a_model_that_stops_fails_the_job_but_keeps_the_review(api, monkeypatch):
    calls = stub_pipeline(monkeypatch, decide=lambda t, n: "up" if n == 1 else "quota")
    api.holder["llm"] = FakeLLM([])
    done = finish(api, post(api))
    j, f = done["job"], done["advice"]
    assert j["status"] == "failed" and j["error_kind"] == "quota_exhausted" and f["stage"] == "final" and len(calls) == 2
    assert "stopped" in f["model_note"] and f["explanation_source"] == "template" and f["not_yet_checked"]


# --- the explanation ----------------------------------------------------------------------------------------------------------------------
def test_a_model_explanation_that_passes_the_check_is_used_and_one_that_fails_falls_back(api):
    import re

    def good(system, user, schema):
        eq = re.search(r"equity PKR ([\d.,]+)", user).group(1)
        sid = re.search(r"scorecard (\S+-SCORE-\d{4}-\d{2}-\d{2})", user).group(1)
        return ExplanationReply(text=f"Your equity is PKR {eq}. Some picks will lose money.", cited_ids=[sid])

    llm = FakeLLM([good])
    api.holder["explain"] = (llm, "")
    f = finish(api, post(api))["advice"]
    assert f["explanation_source"] == "model" and f["explanation_detail"]["check"]["passed"] and len(llm.calls) == 1
    system, user, schema = llm.calls[0]
    assert "review of a Pakistan Stock Exchange portfolio" in system and "CANDIDATE minimal" in user and "COUNTERFACTUAL:" in user
    assert "ATTENTION R03" in user
    api.holder["explain"] = (FakeLLM([lambda system, user, schema: ExplanationReply(text="It made 37.5 % last year.", cited_ids=[])]), "")
    g = finish(api, post(api, new_cash_pkr=1))["advice"]
    assert g["explanation_source"] == "template" and "37.5" in " ".join(g["explanation_detail"]["model_check"]["problems"])
    api.holder["explain"] = (FakeLLM([LLMUnavailable("down")]), "")
    h = finish(api, post(api, new_cash_pkr=2))["advice"]
    assert h["explanation_source"] == "template" and "the model call failed" in h["explanation_detail"]["model_error"]


@pytest.mark.parametrize("r10, hold, cash", [(None, HOLD, 500_000), ("down", HOLD, 500_000), ("up", HOLD, 0), (None, HOLD[1:], 3_000_000),
                                              ("down", [], 1_000_000)])
def test_the_template_passes_its_own_check_for_every_kind_of_review(r10, hold, cash):
    d = shared_data()
    r = PortfolioRequest(as_of=END, horizon="1_3y", risk_level="moderate", goal="balanced", holdings=hold, cash_pkr=50_000, new_cash_pkr=cash)
    first = build_portfolio(r, d)
    views = {t: DebateView(direction="up", confidence=0.8, composite=0.7, run_id=f"{i:032x}", as_of=END) for i, t in enumerate(first.to_debate)}
    if r10:
        views["R10"] = DebateView(direction=r10, confidence=0.8, composite=0.7, run_id="f" * 32, as_of=END)
    for p in (first, build_portfolio(r, d, views)):
        text, ids = portfolio_template(p)
        res = check(text, ids, portfolio_facts(p), max(160, len(text.split())))
        assert res.passed, res.problems
        assert text.endswith(SOME_PICKS_WILL_LOSE) and not banned_hits(text)


def test_seconds_per_stage_are_logged(api, caplog):
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        f = finish(api, post(api))["advice"]
    assert any("advisor portfolio" in r.getMessage() and "seconds per stage" in r.getMessage() for r in caplog.records)
    assert all(v >= 0 for v in f["timings_s"].values())


# --- errors and no look-ahead ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("body, needle", [
    ({"risk_level": "reckless"}, "unknown risk level"), ({"goal": "lottery"}, "goal"), ({"horizon": "10y"}, None),
    ({"holdings": HOLD + [HOLD[0]]}, "repeated"), ({"holdings": HOLD + [{"ticker": "ZZZZ", "lots": 1, "avg_cost_pkr": 1}]}, "no price"),
    ({"as_of": "2026-12-31"}, "after the newest price"), ({"as_of": "2026-12-05"}, "not a trading day"), ({"review": "quick"}, None),
    ({"cash_pkr": -1}, None), ({"surprise": 1}, None)])
def test_bad_input_is_422_with_a_readable_detail(api, body, needle):
    r = api.post("/advise/portfolio", json={**BODY, **body})
    assert r.status_code == 422, r.text
    if needle:
        assert needle in str(r.json()["detail"])


def test_prices_after_as_of_change_nothing(api):
    s = Settings(_env_file=None)
    fr = realistic_frames(40, 600, seed=7)
    as_of = fr["R00"]["date"].iloc[-11]
    later = {t: f.copy() for t, f in fr.items()}
    for f in later.values():
        f.loc[f["date"] > as_of, ["open", "high", "low", "close"]] *= 3.0
    out = []
    for frames in (fr, later):
        api.holder["data"] = make_pdata(s, frames)
        f = finish(api, post(api, as_of=as_of.isoformat()))["advice"]
        assert all(h["price_date"] <= as_of.isoformat() for h in f["plan"]["holdings"])
        out.append((f["code_plan_id"], f["plan"]["plan_id"], f["explanation"]))
    assert out[0] == out[1]


def test_a_debate_dated_after_as_of_is_never_used(api):
    store(api, "R10", direction="down", as_of=END)
    f = finish(api, post(api, as_of=date(2026, 12, 7).isoformat()))["advice"]
    assert f["stored_debates"] == 0 and all(h["debate"] is None for h in f["plan"]["holdings"])


# --- the Flutter fixtures -------------------------------------------------------------------------------------------------------------------
def test_the_flutter_fixtures_are_recorded_from_the_real_service(tmp_path):
    import json

    from tests.advisor_fixtures import ADVISOR_FUTURE_ID
    from tests.record_flutter_samples import record_advisor_portfolio

    cases = record_advisor_portfolio(tmp_path)
    assert set(cases) == {"portfolio_needs_intake", "portfolio_started", "portfolio_running", "portfolio_finished", "portfolio_not_fully_checked",
                          "portfolio_check_started", "portfolio_check_finished", "portfolio_risk_override", "portfolio_template_fallback",
                          "portfolio_failed", "portfolio_bad_input"}
    files = {c: json.loads((tmp_path / f"{c}.json").read_text(encoding="utf-8")) for c in cases}
    for c, f in files.items():
        assert {"case", "method", "path", "request", "status", "body"} <= set(f) and ADVISOR_FUTURE_ID not in json.dumps(f)
        assert not banned_hits(f["body"])
        if f["status"] == 200:
            assert f["body"]["warning"] == WARNING
            if "advice" in f["body"]:
                assert f["body"]["advice"]["kind"] == "portfolio"
    assert files["portfolio_needs_intake"]["body"]["needs_intake"] and "job" not in files["portfolio_needs_intake"]["body"]
    fin = files["portfolio_finished"]["body"]["advice"]
    assert fin["explanation_source"] == "model" and fin["new_debates"] >= 1
    assert files["portfolio_not_fully_checked"]["body"]["advice"]["not_yet_checked"]
    assert files["portfolio_check_finished"]["body"]["advice"]["not_yet_checked"] == []
    assert files["portfolio_risk_override"]["body"]["advice"]["new_debates"] == 0
    assert files["portfolio_template_fallback"]["body"]["advice"]["explanation_source"] == "template"
    assert files["portfolio_failed"]["body"]["job"]["status"] == "failed" and files["portfolio_bad_input"]["status"] == 422
