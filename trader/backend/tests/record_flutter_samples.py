"""Records sample debate runs for the Flutter app's tests (D40): real FaithfulTrader API responses, made with a scripted fake model on the synthetic
Mizan snapshot of the bridge tests. No network, no GPU, no real data. Not a test (pytest does not collect it); run it from trader/backend:

    python -m tests.record_flutter_samples <out-folder>

It writes one JSON file per case: {"case", "request", "status", "body"} for POST /debate, plus GET /debate/{id}/faithfulness for the ok run, and
(D42) POST /route and POST /lookup: a data answer with a scripted model answer, a redirect, the facts with no model, and the errors. The
`prompts` and `templates` fields of a run (the full prompt texts, tens of kilobytes) and the raw model outputs inside `calls` are cut to keep the files
small; every other field is exactly what the API sent. The Flutter app does not read the cut fields.

Advisor B3b (D49), B4b (D50) and B5b (D52): `python -m tests.record_flutter_samples --advisor <folder>` records only the advisor routes' replies
(`record_advisor`: the starter; `record_advisor_stock`: Q2 stock advice): the real service on a synthetic Mizan snapshot of 14 stocks
(tests/advisor_fixtures.py) with a scripted fake model (`AdvisorScript`); bodies uncut."""

import json
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.agents.debate import build_debate_context
from app.api.debate import get_debate_llm
from app.api.search import get_lookup_llm
from app.core.config import get_settings
from app.llm import FakeLLM
from app.main import create_app
from tests.debate_helpers import bear_arg, bull_arg, judge_dec
from tests.mizan_bridge_helpers import AS_OF, bsettings, write_mizan_snapshot

CUT = ("prompts", "templates")


def trim(body):
    """Empties the prompt texts and raw model outputs (see the module docstring); everything else is left as sent."""
    if not isinstance(body, dict):
        return body
    run = body.get("run")
    if isinstance(run, dict):
        for k in CUT:
            if k in run:
                run[k] = {} if isinstance(run[k], dict) else []
    for rep in (run.get("faithfulness") if isinstance(run, dict) else None, body.get("report")):
        if isinstance(rep, dict):
            for c in rep.get("calls") or []:
                c["raw_outputs"] = []
    return body


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="flutter-samples-"))
    write_mizan_snapshot(tmp / "snaps", "shared")
    st = bsettings(tmp, tmp / "snaps", mizan_snapshot_name="shared")
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    client = TestClient(app)

    from app.bridge.mizan import load_mizan_store
    store = load_mizan_store(st)
    ctx = build_debate_context(store, "OGDC", AS_OF, 2, st)

    def run(case, script, request, status_expected):
        app.dependency_overrides[get_debate_llm] = lambda: FakeLLM(script)
        r = client.post("/debate", json=request)
        assert r.status_code == status_expected, (case, r.status_code, r.text)
        rec = {"case": case, "request": request, "status": r.status_code, "body": trim(r.json())}
        (out / f"debate_{case}.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        return r.json()

    base = {"ticker": "OGDC", "as_of": str(AS_OF), "horizon_days": 2, "faithful": True, "level": "L0"}
    ok = run("ok", [bull_arg(ctx), bear_arg(ctx), judge_dec(ctx)], base, 200)
    f = client.get(f"/debate/{ok['run']['run_id']}/faithfulness")
    assert f.status_code == 200, f.text
    (out / "faithfulness_ok.json").write_text(json.dumps({"case": "faithfulness_ok", "status": 200, "body": trim(f.json())}, indent=1,
                                                         ensure_ascii=False) + "\n", encoding="utf-8")
    # the plain judge says DOWN with a verdict for one claim only (low coverage), the retried judge says UP: contested, final = hold
    down = judge_dec(ctx, claims=("B1",), direction="down", expected_move_pct=-0.5, bull_score=4.0, bear_score=6.0)
    run("contested", [bull_arg(ctx), bear_arg(ctx), down, judge_dec(ctx)], base, 200)
    hold = judge_dec(ctx, abstain=True, direction="flat", expected_move_pct=0.0, bull_score=5.0, bear_score=5.0, confidence=0.3)
    run("abstain", [bull_arg(ctx), bear_arg(ctx), hold], base, 200)
    run("invalid_output", ["not json", "still not json"], base, 502)
    run("bad_horizon", [], {**base, "horizon_days": 3}, 422)
    run("unknown_ticker", [], {**base, "ticker": "ZZZZ"}, 404)
    # the API's own answer when no model is configured (LLM_PROVIDER=fake)
    del app.dependency_overrides[get_debate_llm]
    r = client.post("/debate", json=base)
    assert r.status_code == 503, r.text
    (out / "debate_no_model.json").write_text(json.dumps({"case": "no_model", "request": base, "status": 503, "body": r.json()}, indent=1) + "\n",
                                              encoding="utf-8")
    # the two search bars (D42)
    def save(case, request, r, status_expected, path="/lookup"):
        assert r.status_code == status_expected, (case, r.status_code, r.text)
        (out / f"{case}.json").write_text(json.dumps({"case": case, "path": path, "request": request, "status": r.status_code, "body": r.json()},
                                                     indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        return r.json()

    for case, text in (("route_lookup", "OGDC closing price last 5 days"), ("route_analysis", "According to my stocks, what should I do?")):
        save(case, {"text": text}, client.post("/route", json={"text": text}), 200, "/route")
    from app.search.lookup import LookupAnswer, LookupClaim
    facts = client.post("/lookup", json={"text": "OGDC closing price last 5 days", "use_model": False}).json()["result"]
    last = facts["prices"][-1]
    answer = LookupAnswer(answer=f"OGDC closed at {last['close']:.2f} on {last['date']}.",
                          claims=[LookupClaim(text=f"Close {last['close']:.2f} on {last['date']}.", evidence_ids=[last["id"]]),
                                  LookupClaim(text="A made-up figure.", evidence_ids=["OGDC-PRICE-2099-01-01"])],
                          general_knowledge=["Oil and Gas Development Company is a state-owned exploration and production company."])
    app.dependency_overrides[get_lookup_llm] = lambda: (lambda backend: FakeLLM([answer]))
    req = {"text": "OGDC closing price last 5 days", "backend": "codex"}
    save("lookup_ok", req, client.post("/lookup", json=req), 200)
    req = {"text": "Should I sell OGDC now?", "backend": "codex"}
    save("lookup_redirect", req, client.post("/lookup", json=req), 200)
    del app.dependency_overrides[get_lookup_llm]
    req = {"text": "OGDC price"}
    save("lookup_no_model", req, client.post("/lookup", json=req), 200)
    req = {"text": "what is the price"}
    save("lookup_no_stock", req, client.post("/lookup", json=req), 422)
    req = {"text": "ZZZZ price", "ticker": "ZZZZ"}
    save("lookup_unknown_ticker", req, client.post("/lookup", json=req), 404)
    print(f"wrote {len(list(out.glob('*.json')))} files to {out}")


# --- the advisor's starter route (B3b, D49) ------------------------------------------------------------------------------------------------
class AdvisorScript:
    """A scripted fake model for the whole starter flow on the synthetic advisor snapshot: it answers each call from its schema and from the stock
    named in the prompt (bull, bear, judge, the claim-support check, the explanation). `down`: stocks whose judge says down (swapped by rule 6);
    `gate` / `entered`: the first debate call waits (to record a running job); `quota`: every debate call fails with a used-up quota;
    `explanation`: "ok" (passes the code check) or "bad" (a made-up number: the template is used)."""

    def __init__(self, store, settings, as_of, horizon, down=(), gate=None, entered=None, quota=False, explanation="ok", down_confidence=None):
        self.store, self.settings, self.as_of, self.horizon = store, settings, as_of, horizon
        self.down_confidence = down_confidence           # B4b: a confident "down" (the default 0.55 is below SELL_CONFIDENCE_MIN)
        self.down, self.gate, self.entered, self.quota, self.explanation = set(down), gate, entered, quota, explanation
        self.ctx, self.first = {}, True

    def ticker(self, user):
        from tests.advisor_fixtures import ADVISOR_SNAPSHOT_TICKERS
        return next(t for t in ADVISOR_SNAPSHOT_TICKERS if f"{t}-IND-" in user)

    def __call__(self, system, user, schema):
        import re

        from tests.debate_helpers import bear_arg, bull_arg, judge_dec
        from tests.faith_helpers import SupportScript
        if schema.__name__ == "ExplanationReply" and "REVIEW:" in user:            # B5b: the portfolio review's facts sheet
            from app.advisor.explain import ExplanationReply
            eq = re.search(r"equity PKR ([\d.,]+)", user).group(1)
            sid = re.search(r"([A-Z0-9]+-SCORE-\d{4}-\d{2}-\d{2})", user).group(1)
            rec = re.search(r"CANDIDATE (\w+) RECOMMENDED", user)
            text = (f"Your portfolio is worth PKR {eq}. The rules recommend the {rec.group(1) if rec else 'no'} candidate; the others are shown too. "
                    f"Some picks will lose money, and the range of outcomes includes losses.")
            if self.explanation == "bad":
                text += " Last year this mix made 37.5 %."
            return ExplanationReply(text=text, cited_ids=[sid])
        if schema.__name__ == "ExplanationReply" and "QUESTION:" in user:          # B4b: the stock advice's facts sheet
            from app.advisor.explain import ExplanationReply
            eq = re.search(r"equity PKR ([\d.,]+)", user).group(1)
            sid = re.search(r"scorecard (\S+-SCORE-\d{4}-\d{2}-\d{2})", user).group(1)
            rec = re.search(r"OPTION (\w+) RECOMMENDED", user)
            text = (f"Your portfolio is worth PKR {eq}. The rules recommend the option {rec.group(1) if rec else 'none'}; other options are shown. "
                    f"Some picks will lose money, and the range of outcomes includes losses.")
            if self.explanation == "bad":
                text += " Last year this mix made 37.5 %."
            return ExplanationReply(text=text, cited_ids=[sid])
        if schema.__name__ == "ExplanationReply":
            from app.advisor.explain import ExplanationReply
            pick = re.search(r"PICK (\S+) \(.*?\): (\d+) lots, ([\d.,]+) % of the amount", user)
            cash = re.search(r"CASH: PKR ([\d.,]+) left in cash", user)
            sid = re.search(r"scorecard (\S+-SCORE-\d{4}-\d{2}-\d{2})", user).group(1)
            text = (f"The plan puts {pick.group(3)} % of the amount in {pick.group(1)} and keeps PKR {cash.group(1)} in cash. Some picks will lose "
                    f"money, and the range of outcomes includes losses.")
            if self.explanation == "bad":
                text += " Last year this mix made 37.5 %."
            return ExplanationReply(text=text, cited_ids=[sid])
        if self.first:
            self.first = False
            if self.entered is not None:
                self.entered.set()
            if self.gate is not None:
                self.gate.wait(60)
        if self.quota:
            from app.llm.errors import QuotaExhausted
            raise QuotaExhausted("daily quota used up; it resets at 00:00 UTC", "fake", "fake", "2026-12-10T00:00:00+00:00")
        t = self.ticker(user)
        if t not in self.ctx:
            self.ctx[t] = build_debate_context(self.store, t, self.as_of, self.horizon, self.settings)
        ctx = self.ctx[t]
        n = schema.__name__
        if n == "AgentArgument":
            return bull_arg(ctx) if "BULL analyst" in system else bear_arg(ctx)
        if n == "JudgeDecision":
            if t in self.down:
                extra = {"confidence": self.down_confidence} if self.down_confidence is not None else {}
                return judge_dec(ctx, direction="down", expected_move_pct=-0.5, bull_score=4.0, bear_score=6.0, **extra)
            return judge_dec(ctx)
        if n == "ClaimAnalysisBatch":
            return SupportScript({c: "supported" for c in ("B1", "B2", "R1", "R2")})(system, user, schema)
        raise AssertionError(f"unexpected schema {n}")


def record_advisor(out: Path) -> list[str]:
    """POST /advise/starter and GET /advise/jobs/{id} from the real service (real advisor data path, real debate pipeline and store, real evidence
    check of stored runs) with the scripted fake model on the synthetic advisor snapshot: started, running, finished (a stored run reused, new
    debates, a swap, a checked model explanation), a template fallback, a failed job, bad input, an unknown job and the warm-up status. Bodies are
    exactly what the API sent."""
    import threading

    from app.advisor.starter import build_starter
    from app.advisor.starter_schemas import StarterRequest
    from app.api.advisor import advisor_data_for, get_explain_llm, warm_advisor
    from app.api.evidence import _mizan_store
    from app.api.portfolio import get_suggest_llm
    from tests.advisor_fixtures import write_advisor_mizan_snapshot

    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="flutter-advisor-"))
    write_advisor_mizan_snapshot(tmp / "snaps", "advisor")
    st = bsettings(tmp, tmp / "snaps", mizan_snapshot_name="advisor", advisor_warm_on_start=False)
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    client = TestClient(app)
    store = _mizan_store(app, st)
    data = advisor_data_for(app, st)
    as_of = data.market.latest_date()
    h, level = st.advisor_starter_debate_horizon_days, st.advisor_starter_debate_level
    holder = {"llm": None, "explain": None}
    app.dependency_overrides[get_suggest_llm] = lambda: holder["llm"]
    app.dependency_overrides[get_explain_llm] = lambda: (lambda backend: (holder["explain"], "" if holder["explain"] else "no model"))
    written: list[str] = []

    def save(case, method, path, request, r, status):
        assert r.status_code == status, (case, r.status_code, r.text)
        (out / f"{case}.json").write_text(json.dumps({"case": case, "method": method, "path": path, "request": request, "status": r.status_code,
                                                      "body": r.json()}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(case)
        return r.json()

    def script(**kw):
        return AdvisorScript(store, st, as_of, h, **kw)

    def finish(job_id):
        app.state.advice_jobs.wait(job_id, 180)
        return client.get(f"/advise/jobs/{job_id}")

    save("advise_status", "GET", "/advise/status", None, client.get("/advise/status"), 200)       # no warm-up yet (off in these settings)
    warm_advisor(app, st)
    save("advise_status_warm", "GET", "/advise/status", None, client.get("/advise/status"), 200)

    body = {"amount_pkr": 1_000_000, "risk_level": "Balanced", "goal": "balanced", "horizon": "1_3y", "experience": "beginner"}
    picks = [p.ticker for p in build_starter(StarterRequest(**{**body, "as_of": as_of}), data).picks]
    # a stored run for the second pick, made by POST /debate with no question: the starter job reuses it (same evidence, level and horizon)
    app.dependency_overrides[get_debate_llm] = lambda: FakeLLM([script()] * 8)
    r = client.post("/debate", json={"ticker": picks[1], "as_of": str(as_of), "horizon_days": h, "faithful": True, "level": level})
    assert r.status_code == 200 and r.json()["run"]["status"] == "ok", r.text

    gate, entered = threading.Event(), threading.Event()
    holder["llm"] = FakeLLM([script(down={picks[0]}, gate=gate, entered=entered)] * 200)
    holder["explain"] = FakeLLM([script(explanation="ok")])
    started = save("starter_started", "POST", "/advise/starter", body, client.post("/advise/starter", json=body), 200)
    job = started["job"]["job_id"]
    assert entered.wait(60)
    running = save("starter_running", "GET", f"/advise/jobs/{job}", None, client.get(f"/advise/jobs/{job}"), 200)
    assert running["job"]["status"] == "running" and running["advice"]["stage"] == "code"
    gate.set()
    done = save("starter_finished", "GET", f"/advise/jobs/{job}", None, finish(job), 200)
    a = done["advice"]
    assert done["job"]["status"] == "done" and a["stage"] == "final" and a["explanation_source"] == "model" and a["swaps"]
    assert a["stored_debates"] >= 1 and 1 <= a["new_debates"] <= st.advisor_starter_max_new_debates
    code = {x["ticker"] for x in started["advice"]["plan"]["picks"]}
    gone = code - {x["ticker"] for x in a["plan"]["picks"]}
    assert gone == {x["ticker"] for x in a["swaps"]} | {x["ticker"] for x in a["left_plan"]}     # every pick that left is explained

    holder["llm"] = FakeLLM([script()] * 200)
    holder["explain"] = FakeLLM([script(explanation="bad")])
    body2 = {**body, "amount_pkr": 500_000}
    r = client.post("/advise/starter", json=body2)
    assert r.status_code == 200, r.text
    tpl = save("starter_template_fallback", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body2, finish(r.json()["job"]["job_id"]), 200)
    assert tpl["advice"]["explanation_source"] == "template" and not tpl["advice"]["explanation_detail"]["model_check"]["passed"]

    days = sorted(data.market.frames[picks[0]]["date"])
    body3 = {**body, "as_of": str(days[-2])}                                  # the day before: no stored run, so a new debate is needed
    holder["llm"] = FakeLLM([script(quota=True)] * 20)
    holder["explain"] = None
    r = client.post("/advise/starter", json=body3)
    assert r.status_code == 200, r.text
    failed = save("starter_failed", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body3, finish(r.json()["job"]["job_id"]), 200)
    assert failed["job"]["status"] == "failed" and failed["job"]["error_kind"] == "quota_exhausted"
    assert failed["advice"]["explanation_source"] == "template"

    bad = {**body, "risk_level": "reckless"}
    save("starter_bad_input", "POST", "/advise/starter", bad, client.post("/advise/starter", json=bad), 422)
    late = {**body, "as_of": "2026-12-31"}
    save("starter_as_of_after_data", "POST", "/advise/starter", late, client.post("/advise/starter", json=late), 422)
    save("starter_unknown_job", "GET", "/advise/jobs/nope", None, client.get("/advise/jobs/nope"), 404)
    return written


def record_advisor_stock(out: Path) -> list[str]:
    """B4b (D50): POST /advise/stock and GET /advise/jobs/{id} from the real service (real advisor data path, real L2 debate pipeline and store,
    real evidence check of stored runs) with the scripted fake model on the synthetic advisor snapshot: started, running, finished with a confident
    "down" (a stored run reused, new debates, a checked model explanation), a weak row with no model, the same question at another risk level
    (every run stored, so no model call), a template fallback, a failed job, bad input and a stock that is not held. Bodies exactly as sent."""
    import threading

    from app.advisor.stock import build_stock
    from app.advisor.stock_schemas import StockRequest
    from app.api.advisor import advisor_data_for, get_explain_llm
    from app.api.evidence import _mizan_store
    from app.api.portfolio import get_suggest_llm
    from tests.advisor_fixtures import write_advisor_mizan_snapshot

    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="flutter-advisor-stock-"))
    write_advisor_mizan_snapshot(tmp / "snaps", "advisor")
    st = bsettings(tmp, tmp / "snaps", mizan_snapshot_name="advisor", advisor_warm_on_start=False)
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    client = TestClient(app)
    store = _mizan_store(app, st)
    data = advisor_data_for(app, st)
    as_of = data.market.latest_date()
    h, level = st.advisor_stock_debate_horizon_days, st.advisor_stock_debate_level
    holder = {"llm": None, "explain": None}
    app.dependency_overrides[get_suggest_llm] = lambda: holder["llm"]
    app.dependency_overrides[get_explain_llm] = lambda: (lambda backend: (holder["explain"], "" if holder["explain"] else "no model"))
    written: list[str] = []

    def save(case, method, path, request, r, status):
        assert r.status_code == status, (case, r.status_code, r.text)
        (out / f"{case}.json").write_text(json.dumps({"case": case, "method": method, "path": path, "request": request, "status": r.status_code,
                                                      "body": r.json()}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(case)
        return r.json()

    def script(**kw):
        return AdvisorScript(store, st, as_of, h, down_confidence=0.7, **kw)

    def finish(job_id):
        app.state.advice_jobs.wait(job_id, 300)
        return client.get(f"/advise/jobs/{job_id}")

    X = "OGDC"
    hold = [{"ticker": "OGDC", "lots": 800, "avg_cost_pkr": 120.0}, {"ticker": "HUBC", "lots": 300, "avg_cost_pkr": 90.0},
            {"ticker": "KEL", "lots": 2000, "avg_cost_pkr": 5.0}]
    body = {"ticker": X, "horizon": "1_3y", "risk_level": "Balanced", "goal": "balanced", "holdings": hold, "cash_pkr": 50_000,
            "new_cash_pkr": 100_000}
    req = StockRequest(**{**{k: v for k, v in body.items()}, "as_of": as_of})
    first = build_stock(req, data)
    # a stored L2 run of the first candidate, made by POST /debate with no question: the stock job reuses it (same evidence, level and horizon)
    cand = first.to_debate[1]
    app.dependency_overrides[get_debate_llm] = lambda: FakeLLM([script()] * 40)
    r = client.post("/debate", json={"ticker": cand, "as_of": str(as_of), "horizon_days": h, "faithful": True, "level": level})
    assert r.status_code == 200 and r.json()["run"]["status"] == "ok", r.text

    gate, entered = threading.Event(), threading.Event()
    holder["llm"] = FakeLLM([script(down={X}, gate=gate, entered=entered)] * 400)
    holder["explain"] = FakeLLM([script(explanation="ok")])
    started = save("stock_started", "POST", "/advise/stock", body, client.post("/advise/stock", json=body), 200)
    job = started["job"]["job_id"]
    assert entered.wait(60)
    running = save("stock_running", "GET", f"/advise/jobs/{job}", None, client.get(f"/advise/jobs/{job}"), 200)
    assert running["job"]["status"] == "running" and running["advice"]["stage"] == "code"
    gate.set()
    done = save("stock_finished_down", "GET", f"/advise/jobs/{job}", body, finish(job), 200)
    a = done["advice"]
    assert done["job"]["status"] == "done" and a["plan"]["debate"]["row"] == "down_confident", a["plan"]["debate"]
    assert a["explanation_source"] == "model" and a["stored_debates"] >= 1 and a["new_debates"] >= 1

    # the same question at another risk level: every debatable stock gets a stored L2 run first, so the job calls no model at all
    for t in sorted(data.universe.tickers()):
        if t in data.candidates:
            app.dependency_overrides[get_debate_llm] = lambda: FakeLLM([script(down={X})] * 40)
            client.post("/debate", json={"ticker": t, "as_of": str(as_of), "horizon_days": h, "faithful": True, "level": level})
    holder["llm"] = FakeLLM([])                                               # any model call would fail the job
    holder["explain"] = None
    body2 = {**body, "risk_level": "Growth"}
    r = client.post("/advise/stock", json=body2)
    assert r.status_code == 200, r.text
    ov = save("stock_risk_override", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body2, finish(r.json()["job"]["job_id"]), 200)
    assert ov["job"]["status"] == "done" and ov["advice"]["new_debates"] == 0 and ov["advice"]["plan"]["risk_level"] == "aggressive"

    holder["llm"] = FakeLLM([script(down={X})] * 400)
    holder["explain"] = FakeLLM([script(explanation="bad")])
    body3 = {**body, "new_cash_pkr": 200_000}
    r = client.post("/advise/stock", json=body3)
    assert r.status_code == 200, r.text
    tpl = save("stock_template_fallback", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body3, finish(r.json()["job"]["job_id"]), 200)
    assert tpl["advice"]["explanation_source"] == "template" and not tpl["advice"]["explanation_detail"]["model_check"]["passed"]

    days = sorted(data.market.frames[X]["date"])
    body4 = {**body, "as_of": str(days[-2])}                                  # the day before: no stored run, so a new debate is needed
    holder["llm"] = FakeLLM([script(quota=True)] * 20)
    holder["explain"] = None
    r = client.post("/advise/stock", json=body4)
    assert r.status_code == 200, r.text
    failed = save("stock_failed", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body4, finish(r.json()["job"]["job_id"]), 200)
    assert failed["job"]["status"] == "failed" and failed["job"]["error_kind"] == "quota_exhausted"

    holder["llm"] = None                                                      # no model: no debate, the weak row, the template
    body5 = {**body, "ticker": "HUBC", "as_of": str(days[-3])}
    r = client.post("/advise/stock", json=body5)
    weak = save("stock_finished_weak", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body5, finish(r.json()["job"]["job_id"]), 200)
    assert weak["advice"]["plan"]["debate"]["row"] == "weak" and weak["advice"]["explanation_source"] == "template"
    body6 = {**body, "ticker": "LUCK", "as_of": str(days[-3])}
    r = client.post("/advise/stock", json=body6)
    nh = save("stock_not_held", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body6, finish(r.json()["job"]["job_id"]), 200)
    assert not nh["advice"]["plan"]["position"]["held"]
    bad = {**body, "holdings": hold + [hold[0]]}
    save("stock_bad_input", "POST", "/advise/stock", bad, client.post("/advise/stock", json=bad), 422)
    return written


def record_advisor_portfolio(out: Path) -> list[str]:
    """B5b (D52): POST /advise/portfolio, POST /advise/portfolio/{id}/check and GET /advise/jobs/{id} from the real service (real advisor data
    path, real L2 debate pipeline and store) with the scripted fake model on the synthetic advisor snapshot: the intake questions, started, running,
    finished (a holding's stored 'down' run, new debates of the buys, a checked model explanation), a review left not fully checked and its "check
    these too", the same review at another risk level (every run stored, so no model call), a template fallback, a failed job and bad input."""
    import threading

    from app.api.advisor import advisor_data_for, get_explain_llm
    from app.api.evidence import _mizan_store
    from app.api.portfolio import get_suggest_llm
    from tests.advisor_fixtures import write_advisor_mizan_snapshot

    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="flutter-advisor-portfolio-"))
    write_advisor_mizan_snapshot(tmp / "snaps", "advisor")
    st = bsettings(tmp, tmp / "snaps", mizan_snapshot_name="advisor", advisor_warm_on_start=False)
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    client = TestClient(app)
    store = _mizan_store(app, st)
    data = advisor_data_for(app, st)
    as_of = data.market.latest_date()
    h, level = st.advisor_portfolio_debate_horizon_days, st.advisor_portfolio_debate_level
    holder = {"llm": None, "explain": None}
    app.dependency_overrides[get_suggest_llm] = lambda: holder["llm"]
    app.dependency_overrides[get_explain_llm] = lambda: (lambda backend: (holder["explain"], "" if holder["explain"] else "no model"))
    written: list[str] = []

    def save(case, method, path, request, r, status):
        assert r.status_code == status, (case, r.status_code, r.text)
        (out / f"{case}.json").write_text(json.dumps({"case": case, "method": method, "path": path, "request": request, "status": r.status_code,
                                                      "body": r.json()}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(case)
        return r.json()

    def script(**kw):
        return AdvisorScript(store, st, as_of, h, down_confidence=0.7, **kw)

    def finish(job_id):
        app.state.advice_jobs.wait(job_id, 300)
        return client.get(f"/advise/jobs/{job_id}")

    def stored_run(t, down=()):
        app.dependency_overrides[get_debate_llm] = lambda: FakeLLM([script(down=set(down))] * 40)
        r = client.post("/debate", json={"ticker": t, "as_of": str(as_of), "horizon_days": h, "faithful": True, "level": level})
        assert r.status_code == 200 and r.json()["run"]["status"] == "ok", r.text

    hold = [{"ticker": "OGDC", "lots": 800, "avg_cost_pkr": 120.0}, {"ticker": "HUBC", "lots": 300, "avg_cost_pkr": 90.0},
            {"ticker": "LUCK", "lots": 100, "avg_cost_pkr": 600.0}, {"ticker": "KEL", "lots": 2000, "avg_cost_pkr": 5.0}]
    body = {"horizon": "1_3y", "risk_level": "Balanced", "goal": "balanced", "holdings": hold, "cash_pkr": 50_000, "new_cash_pkr": 2_000_000}
    intake = {k: v for k, v in body.items() if k not in ("risk_level", "goal")}
    q = save("portfolio_needs_intake", "POST", "/advise/portfolio", intake, client.post("/advise/portfolio", json=intake), 200)
    assert q["needs_intake"] and q["missing"] == ["risk_level", "goal"]

    stored_run("OGDC", down={"OGDC"})                                         # a holding's stored L2 'down' run: the job reuses it
    gate, entered = threading.Event(), threading.Event()
    holder["llm"] = FakeLLM([script(gate=gate, entered=entered)] * 400)
    holder["explain"] = FakeLLM([script(explanation="ok")])
    started = save("portfolio_started", "POST", "/advise/portfolio", body, client.post("/advise/portfolio", json=body), 200)
    job = started["job"]["job_id"]
    assert started["advice"]["plan"]["to_debate"] and entered.wait(60)
    running = save("portfolio_running", "GET", f"/advise/jobs/{job}", None, client.get(f"/advise/jobs/{job}"), 200)
    assert running["job"]["status"] == "running" and running["advice"]["stage"] == "code"
    gate.set()
    done = save("portfolio_finished", "GET", f"/advise/jobs/{job}", body, finish(job), 200)
    a = done["advice"]
    assert done["job"]["status"] == "done" and a["explanation_source"] == "model" and a["new_debates"] >= 1, a.get("model_note")
    assert next(x for x in a["holding_debates"] if x["ticker"] == "OGDC")["source"] == "stored"

    # a review left not fully checked (K = 1 for this case), then "check these too"
    days = sorted(data.market.frames["OGDC"]["date"])
    st1 = st.model_copy(update={"advisor_portfolio_k_interactive": 1})
    app.dependency_overrides[get_settings] = lambda: st1
    holder["llm"] = FakeLLM([AdvisorScript(store, st, days[-2], h, down_confidence=0.7)] * 400)      # scripted for that day's evidence
    holder["explain"] = None
    body2 = {**body, "as_of": str(days[-2])}
    r = client.post("/advise/portfolio", json=body2)
    assert r.status_code == 200, r.text
    part = save("portfolio_not_fully_checked", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body2, finish(r.json()["job"]["job_id"]), 200)
    assert part["advice"]["not_yet_checked"] and part["advice"]["new_debates"] == 1, part["advice"]["not_yet_checked"]
    path = f"/advise/portfolio/{r.json()['job']['job_id']}/check"
    c = save("portfolio_check_started", "POST", path, {}, client.post(path, json={}), 200)
    chk = save("portfolio_check_finished", "GET", f"/advise/jobs/{c['job']['job_id']}", None, finish(c["job"]["job_id"]), 200)
    assert chk["advice"]["checks"] == 1 and chk["advice"]["not_yet_checked"] == [] and chk["advice"]["k_name"] == "ADVISOR_PORTFOLIO_K_DEEP"
    assert any(x["side"] == "buy" for k in chk["advice"]["plan"]["candidates"] for x in k["trades"]), "the checked trades are bought"
    app.dependency_overrides[get_settings] = lambda: st

    # the same review at another risk level: every debatable stock has a stored L2 run, so the job calls no model at all
    for t in sorted(data.universe.tickers()):
        if t in data.candidates and t != "OGDC":
            stored_run(t)
    holder["llm"] = FakeLLM([])
    body3 = {**body, "risk_level": "Growth"}
    r = client.post("/advise/portfolio", json=body3)
    assert r.status_code == 200, r.text
    ov = save("portfolio_risk_override", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body3, finish(r.json()["job"]["job_id"]), 200)
    assert ov["job"]["status"] == "done" and ov["advice"]["new_debates"] == 0 and ov["advice"]["plan"]["risk_level"] == "aggressive"

    holder["explain"] = FakeLLM([script(explanation="bad")])
    body4 = {**body, "new_cash_pkr": 2_100_000}
    r = client.post("/advise/portfolio", json=body4)
    tpl = save("portfolio_template_fallback", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body4, finish(r.json()["job"]["job_id"]), 200)
    assert tpl["advice"]["explanation_source"] == "template" and not tpl["advice"]["explanation_detail"]["model_check"]["passed"]

    body5 = {**body, "as_of": str(days[-3])}                                  # no stored run that day: a new debate is needed
    holder["llm"] = FakeLLM([script(quota=True)] * 20)
    holder["explain"] = None
    r = client.post("/advise/portfolio", json=body5)
    failed = save("portfolio_failed", "GET", f"/advise/jobs/{r.json()['job']['job_id']}", body5, finish(r.json()["job"]["job_id"]), 200)
    assert failed["job"]["status"] == "failed" and failed["job"]["error_kind"] == "quota_exhausted"
    bad = {**body, "holdings": hold + [hold[0]]}
    save("portfolio_bad_input", "POST", "/advise/portfolio", bad, client.post("/advise/portfolio", json=bad), 422)
    return written


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--advisor":                  # the advisor replies (B3b, B4b): python -m tests.record_flutter_samples --advisor <folder>
        out = Path(sys.argv[2] if len(sys.argv) > 2 else "flutter-samples-advisor")
        print(f"wrote {len(record_advisor(out)) + len(record_advisor_stock(out)) + len(record_advisor_portfolio(out))} advisor files to {out}")
    else:
        main(Path(sys.argv[1] if len(sys.argv) > 1 else "flutter-samples"))
