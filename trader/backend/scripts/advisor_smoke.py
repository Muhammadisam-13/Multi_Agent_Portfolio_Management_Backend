"""End-to-end smoke test of the advisor (advisor build plan B6). NOT part of the app; an evaluation script.

It starts nothing external: no server, no network, no real model. It runs the starter, Q2 (stock) and Q3 (portfolio) advice through the real routes
(FastAPI TestClient) with `FakeLLM` (the scripted model of tests/record_flutter_samples.py) on a synthetic Mizan snapshot, prints the seconds per stage,
then one PASS / FAIL line for every rule, and ends with one summary line. Exit code 1 if any rule failed, 0 otherwise.

    python scripts/advisor_smoke.py                       # synthetic snapshot (default)
    python scripts/advisor_smoke.py --database [--snapshot demo-v5]   # code stages only, on real data, read-only (see below)

--database reuses scripts/advisor_starter_check.py's read-only loading (one database connection set read-only, counts only, never a URL or a
credential). With real data there is no model and no store, so only the code stages run (starter, stock and portfolio plans from `build_*`); the rules
that need a debate or an explanation are reported as SKIP, not PASS. SKIP does not fail the run. Nothing is written anywhere. Not run on real data
unless you pass --database.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import threading
import time
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

NOT_DEBATABLE = ("KEL", "PAEL")                    # the synthetic snapshot's scored-but-never-debatable fillers
DATE_KEYS = re.compile(r"(^as_of$|_date$|^date$)")
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RISK = ("conservative", "moderate", "aggressive")
LEVEL_NAMES = {"conservative": "Conservative", "moderate": "Balanced", "aggressive": "Growth"}


class Results:
    """PASS / FAIL / SKIP lines, one per rule; a rule gathers its problems and is printed once."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str]] = []

    def add(self, rule: str, problems: list[str], note: str = "") -> None:
        self.rows.append((rule, "FAIL" if problems else "PASS", "; ".join(problems[:5]) if problems else note))

    def skip(self, rule: str, why: str) -> None:
        self.rows.append((rule, "SKIP", why))

    def failed(self) -> int:
        return sum(1 for _, s, _ in self.rows if s == "FAIL")

    def print(self) -> None:
        for rule, status, note in self.rows:
            print(f"{status:<5} {rule}" + (f"  ({note})" if note else ""))


def walk(x, path=""):
    """Every (key, value) of a nested dict / list."""
    if isinstance(x, dict):
        for k, v in x.items():
            yield k, v
            yield from walk(v, f"{path}/{k}")
    elif isinstance(x, list):
        for v in x:
            yield from walk(v, path)


def future_dates(advice: dict, as_of: date) -> list[str]:
    """Date-valued fields of an advice (as_of, price_date, first_date, ...) later than the as_of it was built for."""
    out = []
    for k, v in walk(advice):
        if isinstance(v, str) and DATE_KEYS.search(k) and ISO.match(v) and date.fromisoformat(v) > as_of:
            out.append(f"{k}={v}")
    return out


class Timer:
    def __init__(self) -> None:
        self.rows: list[tuple[str, float]] = []

    def stage(self, name: str):
        t = self

        class _C:
            def __enter__(self_):
                self_.t0 = time.perf_counter()

            def __exit__(self_, *a):
                t.rows.append((name, time.perf_counter() - self_.t0))
        return _C()

    def print(self) -> None:
        print("seconds per stage:")
        for n, s in self.rows:
            print(f"  {n:<34} {s:7.2f}")


# --- the synthetic run ----------------------------------------------------------------------------------------------------------------------
def synthetic(res: Results, tm: Timer) -> None:
    from fastapi.testclient import TestClient

    from app.advisor.starter import build_starter
    from app.advisor.starter_schemas import StarterRequest
    from app.api.advisor import advisor_data_for, get_explain_llm, warm_advisor
    from app.api.evidence import _mizan_store
    from app.api.portfolio import get_suggest_llm
    from app.core.config import get_settings
    from app.evidence.bundle import build_bundle
    from app.llm import FakeLLM
    from app.main import create_app
    from tests.advisor_fixtures import ADVISOR_FUTURE_ID, write_advisor_mizan_snapshot
    from tests.mizan_bridge_helpers import bsettings
    from tests.record_flutter_samples import AdvisorScript

    with tm.stage("setup: snapshot, app, data"):
        tmp = Path(tempfile.mkdtemp(prefix="advisor-smoke-"))
        write_advisor_mizan_snapshot(tmp / "snaps", "advisor")
        st = bsettings(tmp, tmp / "snaps", mizan_snapshot_name="advisor", advisor_warm_on_start=False)
        app = create_app(st)
        app.dependency_overrides[get_settings] = lambda: st
        client = TestClient(app)
        store = _mizan_store(app, st)
        data = advisor_data_for(app, st)
        as_of = data.market.latest_date()
    with tm.stage("warm-up (indicators, scorebook)"):
        warm_advisor(app, st)

    holder = {"llm": None, "explain": None}
    app.dependency_overrides[get_suggest_llm] = lambda: holder["llm"]
    app.dependency_overrides[get_explain_llm] = lambda: (lambda backend: (holder["explain"], "" if holder["explain"] else "no model"))
    from app.api.debate import get_debate_llm  # noqa: F401  (the same override point the recorder uses)

    def script(h, **kw):
        return AdvisorScript(store, st, as_of, h, down_confidence=0.7, **kw)

    def run_job(name, path, body, llm, explain):
        holder["llm"], holder["explain"] = llm, explain
        with tm.stage(name):
            r = client.post(path, json=body)
            assert r.status_code == 200, (name, r.status_code, r.text)
            code = r.json()
            job = code["job"]["job_id"]
            app.state.advice_jobs.wait(job, 300)
            done = client.get(f"/advise/jobs/{job}").json()
        assert done["job"]["status"] == "done", (name, done["job"])
        return code, done["advice"]

    advices: list[tuple[str, dict]] = []

    # starter ------------------------------------------------------------------------------------------------------------------------------
    h = st.advisor_starter_debate_horizon_days
    sbody = {"amount_pkr": 1_000_000, "risk_level": "Balanced", "goal": "balanced", "horizon": "1_3y", "experience": "beginner"}
    picks = [p.ticker for p in build_starter(StarterRequest(**{**sbody, "as_of": as_of}), data).picks]
    s_code, s_ok = run_job("starter: job (debates + explanation)", "/advise/starter", sbody,
                           FakeLLM([script(h, down={picks[0]})] * 200), FakeLLM([script(h, explanation="ok")]))
    _, s_bad = run_job("starter: job, bad explanation", "/advise/starter", {**sbody, "amount_pkr": 500_000},
                       FakeLLM([script(h)] * 200), FakeLLM([script(h, explanation="bad")]))
    advices += [("starter", s_ok), ("starter (bad explanation)", s_bad)]

    # stock (Q2) ---------------------------------------------------------------------------------------------------------------------------
    hold = [{"ticker": "OGDC", "lots": 800, "avg_cost_pkr": 120.0}, {"ticker": "HUBC", "lots": 300, "avg_cost_pkr": 90.0},
            {"ticker": "KEL", "lots": 2000, "avg_cost_pkr": 5.0}]
    qbody = {"ticker": "OGDC", "horizon": "1_3y", "risk_level": "Balanced", "goal": "balanced", "holdings": hold, "cash_pkr": 50_000,
             "new_cash_pkr": 100_000}
    hq = st.advisor_stock_debate_horizon_days
    _, q_ok = run_job("stock: job (L2 debates + explanation)", "/advise/stock", qbody,
                      FakeLLM([script(hq, down={"OGDC"})] * 400), FakeLLM([script(hq, explanation="ok")]))
    _, q_bad = run_job("stock: job, bad explanation", "/advise/stock", {**qbody, "new_cash_pkr": 200_000},
                       FakeLLM([script(hq, down={"OGDC"})] * 400), FakeLLM([script(hq, explanation="bad")]))
    advices += [("stock", q_ok), ("stock (bad explanation)", q_bad)]

    # portfolio (Q3) -----------------------------------------------------------------------------------------------------------------------
    hp = st.advisor_portfolio_debate_horizon_days
    phold = hold + [{"ticker": "LUCK", "lots": 100, "avg_cost_pkr": 600.0}]
    pbody = {"horizon": "1_3y", "risk_level": "Balanced", "goal": "balanced", "holdings": phold, "cash_pkr": 50_000, "new_cash_pkr": 2_000_000}
    p_code, p_ok = run_job("portfolio: job (debates + explanation)", "/advise/portfolio", pbody,
                           FakeLLM([script(hp)] * 400), FakeLLM([script(hp, explanation="ok")]))
    _, p_bad = run_job("portfolio: job, bad explanation", "/advise/portfolio", {**pbody, "new_cash_pkr": 2_100_000},
                       FakeLLM([script(hp)] * 400), FakeLLM([script(hp, explanation="bad")]))
    advices += [("portfolio", p_ok), ("portfolio (bad explanation)", p_bad)]
    # K = 1: one new debate, the rest "not yet fully checked"
    app.dependency_overrides[get_settings] = lambda: st.model_copy(update={"advisor_portfolio_k_interactive": 1})
    days = sorted(data.market.frames["OGDC"]["date"])
    one_day = {**pbody, "as_of": str(days[-2])}
    holder["llm"], holder["explain"] = FakeLLM([AdvisorScript(store, st, days[-2], hp, down_confidence=0.7)] * 400), None
    with tm.stage("portfolio: job, K = 1"):
        r = client.post("/advise/portfolio", json=one_day)
        app.state.advice_jobs.wait(r.json()["job"]["job_id"], 300)
        p_k1 = client.get(f"/advise/jobs/{r.json()['job']['job_id']}").json()["advice"]
    app.dependency_overrides[get_settings] = lambda: st
    advices.append(("portfolio (K = 1)", p_k1))

    # risk ordering: the same request at the three levels (code only) ---------------------------------------------------------------------
    with tm.stage("starter: three levels, code only"):
        vols = {}
        for lv in RISK:
            p = build_starter(StarterRequest(**{**sbody, "risk_level": LEVEL_NAMES[lv], "as_of": as_of}), data)
            vols[lv] = p.risk.volatility_pct if p.risk else None

    # ---- the rules -----------------------------------------------------------------------------------------------------------------------
    # 1 no look-ahead
    prob = []
    for name, a in advices:
        prob += [f"{name}: {x}" for x in future_dates(a, as_of)[:2]]
        if ADVISOR_FUTURE_ID in json.dumps(a):
            prob.append(f"{name}: the future item {ADVISOR_FUTURE_ID} appears")
    late = client.post("/advise/starter", json={**sbody, "as_of": "2026-12-31"})
    if late.status_code != 422:
        prob.append(f"as_of after the data gave {late.status_code}, not 422")
    bundle = build_bundle(store, "OGDC", as_of)
    if any(i.date > as_of for i in bundle.items):
        prob.append("a bundle holds an item dated after as_of")
    res.add("no look-ahead", prob, f"{len(advices)} advices, as_of {as_of}")

    # 2 ticker isolation
    prob = []
    tickers = {p["ticker"] for p in s_ok["plan"]["picks"]} | {"OGDC", "HUBC", "LUCK"}
    for t in sorted(tickers):
        b = build_bundle(store, t, as_of)
        bad = {i.ticker for i in b.items} - {t, "MACRO"}
        if bad:
            prob.append(f"{t} bundle holds {sorted(bad)}")
    res.add("ticker isolation", prob, f"{len(tickers)} tickers")

    # 3 a stock that can't be debated is never bought
    prob = []
    for name, a in advices:
        plan = a["plan"]
        if a["kind"] == "starter":
            prob += [f"{name}: pick {p['ticker']}" for p in plan["picks"] if p["ticker"] in NOT_DEBATABLE]
        elif a["kind"] == "stock":
            prob += [f"{name}: buys {t['ticker']}" for o in plan["options"] for t in o["trades"] if t["side"] == "buy" and t["ticker"] in NOT_DEBATABLE]
        else:
            prob += [f"{name}: buys {t['ticker']}" for c in plan["candidates"] for t in c["trades"] if t["side"] == "buy" and t["ticker"] in NOT_DEBATABLE]
    res.add("a stock that can't be debated is never bought", prob, f"{'/'.join(NOT_DEBATABLE)} held in the test portfolios")

    # 4 do no harm (a recommendation is never above the band, never waiting for a debate)
    prob = []
    for name, a in advices:
        plan = a["plan"]
        if a["kind"] == "starter":
            if plan.get("recommended") and (plan["risk"] or {}).get("band", {}).get("label") == "above":
                prob.append(f"{name}: recommended above its band")
        elif a["kind"] == "stock":
            prob += [f"{name}: {o['kind']} recommended while waiting" for o in plan["options"] if o["recommended"] and (o["waiting_for"] or not o["available"])]
        else:
            prob += [f"{name}: {c['kind']} recommended with a trade still waiting for its debate" for c in plan["candidates"]
                     if c["recommended"] and {(t["ticker"], t["side"]) for t in c["trades"]} & {(t["ticker"], t["side"]) for t in c["pending_trades"]}]
    res.add("do no harm", prob)

    # 5 the debate cap
    prob = []
    caps = [("starter", s_ok, st.advisor_starter_max_new_debates), ("stock", q_ok, st.advisor_stock_max_new_debates),
            ("portfolio", p_ok, p_ok["k"]), ("portfolio (K = 1)", p_k1, 1)]
    for name, a, k in caps:
        if a["new_debates"] > k:
            prob.append(f"{name}: {a['new_debates']} new debates, cap {k}")
    res.add("the debate cap", prob, ", ".join(f"{n} {a['new_debates']}/{k}" for n, a, k in caps))

    # 6 turnover under the limit
    prob = []
    ncand = 0
    for name, a in advices:
        if a["kind"] == "portfolio":
            for c in a["plan"]["candidates"]:
                ncand += 1
                if c["turnover_pct"] > c["turnover_limit_pct"] + 1e-9:
                    prob.append(f"{name}: {c['kind']} turnover {c['turnover_pct']} > {c['turnover_limit_pct']}")
                if abs(c["turnover_limit_pct"] - 100 * st.advisor_portfolio_turnover_max) > 1e-6:
                    prob.append(f"{name}: limit {c['turnover_limit_pct']} is not the setting")
    res.add("turnover under the limit", prob, f"{ncand} candidates")

    # 7 a plan above its band is never recommended
    prob = []
    n_above = 0
    for name, a in advices:
        plan = a["plan"]
        if a["kind"] == "starter":
            items = [(plan.get("recommended"), (plan["risk"] or {}).get("band", {}).get("label"))]
        elif a["kind"] == "stock":
            items = [(o["recommended"], o["band_label"]) for o in plan["options"]]
        else:
            items = [(c["recommended"], c["band_label"]) for c in plan["candidates"]]
        for rec, label in items:
            n_above += label == "above"
            if rec and label == "above":
                prob.append(f"{name}: recommended and above")
    if prob or n_above:
        res.add("a plan above its band is never recommended", prob, f"{n_above} plans above their band in this run")
    else:
        res.skip("a plan above its band is never recommended", "not exercised: no plan was above its band in this run (the unit tests cover it)")

    # 8 the explanation check and its template fallback
    prob = []
    for name, a in advices:
        d = a.get("explanation_detail") or {}
        if name.endswith("(bad explanation)"):
            if a.get("explanation_source") != "template":
                prob.append(f"{name}: source {a.get('explanation_source')}, expected template")
            if (d.get("model_check") or {}).get("passed", True):
                prob.append(f"{name}: the made-up number passed the check")
            if not (d.get("check") or {}).get("passed"):
                prob.append(f"{name}: the template failed its own check")
    for name, a in advices:
        if a.get("explanation_source") == "model" and not (a["explanation_detail"].get("model_check") or a["explanation_detail"].get("check") or {}).get("passed"):
            prob.append(f"{name}: a model explanation shown without passing the check")
    models = [n for n, a in advices if a.get("explanation_source") == "model"]
    if not models:
        prob.append("no run showed a checked model explanation")
    res.add("the explanation check and its template fallback", prob, f"model explanations kept: {len(models)}")

    # 9 risk ordering. Checked on the 40-stock realistic fixture of the D48 tests (seed 7); the 14-stock snapshot is printed too (see the note)
    from tests.test_advisor_starter_d48 import rdata, rreq
    with tm.stage("starter: three levels, 40-stock fixture"):
        big = rdata(seed=7)
        bvols = {lv: build_starter(rreq(risk_level=lv), big).risk.volatility_pct for lv in RISK}
    vals = [bvols[lv] for lv in RISK]
    prob = [] if vals[0] <= vals[1] <= vals[2] else [f"volatility % {bvols}"]
    snap = [vols[lv] for lv in RISK]
    snap_ok = all(v is not None for v in snap) and snap[0] <= snap[1] <= snap[2]
    res.add("risk ordering conservative <= moderate <= aggressive", prob,
            "40-stock fixture, vol % " + " <= ".join(f"{v:.2f}" for v in vals)
            + ("" if snap_ok else "; NOTE the 14-stock snapshot is NOT ordered: " + ", ".join(f"{v:.2f}" for v in snap) + " (known P2 limit, D48/D49)"))


# --- the database run (code only, read-only) ------------------------------------------------------------------------------------------------
def database(res: Results, tm: Timer, snapshot: str, as_of: date) -> None:
    from app.advisor.portfolio import build_portfolio
    from app.advisor.portfolio_schemas import PortfolioRequest
    from app.advisor.starter import build_starter
    from app.advisor.starter_schemas import StarterRequest
    from app.advisor.stock import build_stock
    from app.advisor.stock_schemas import StockRequest
    from scripts.advisor_starter_check import database_data

    with tm.stage("database: load prices and items"):
        data = database_data(snapshot)
    with tm.stage("warm-up"):
        data.warm(as_of)
    deb = sorted(data.universe.tickers())
    base = dict(horizon="1_3y", goal="balanced")
    plans, vols = {}, {}
    with tm.stage("starter: three levels"):
        for lv in RISK:
            p = build_starter(StarterRequest(amount_pkr=1_000_000, risk_level=LEVEL_NAMES[lv], experience="beginner", as_of=as_of, **base), data)
            plans[lv] = p
            vols[lv] = p.risk.volatility_pct if p.risk else None
    hold = [{"ticker": deb[0], "lots": 100, "avg_cost_pkr": 100.0}, {"ticker": deb[1], "lots": 100, "avg_cost_pkr": 100.0}]
    with tm.stage("stock: code answer"):
        sp = build_stock(StockRequest(ticker=deb[0], risk_level="Balanced", holdings=hold, cash_pkr=50_000, new_cash_pkr=100_000, as_of=as_of, **base), data)
    with tm.stage("portfolio: code answer"):
        pp = build_portfolio(PortfolioRequest(risk_level="Balanced", holdings=hold, cash_pkr=50_000, new_cash_pkr=1_000_000, as_of=as_of, **base), data)

    res.add("no look-ahead", [f"{n} as_of {p.as_of}" for n, p in [("stock", sp), ("portfolio", pp)] if p.as_of > as_of], f"as_of {as_of}")
    res.skip("ticker isolation", "needs the Mizan store (not used with --database)")
    allowed = set(deb)
    res.add("a stock that can't be debated is never bought",
            [f"starter pick {p.ticker}" for pl in plans.values() for p in pl.picks if p.ticker not in allowed]
            + [f"stock buys {t.ticker}" for o in sp.options for t in o.trades if t.side == "buy" and t.ticker not in allowed]
            + [f"portfolio buys {t.ticker}" for c in pp.candidates for t in c.trades if t.side == "buy" and t.ticker not in allowed],
            f"{len(allowed)} debatable stocks")
    res.add("do no harm",
            [f"stock {o.kind}" for o in sp.options if o.recommended and (o.waiting_for or not o.available)]
            + [f"portfolio {c.kind}" for c in pp.candidates
               if c.recommended and {(t.ticker, t.side) for t in c.trades} & {(t.ticker, t.side) for t in c.pending_trades}])
    res.skip("the debate cap", "no debates are run with --database")
    res.add("turnover under the limit", [f"{c.kind} {c.turnover_pct} > {c.turnover_limit_pct}" for c in pp.candidates if c.turnover_pct > c.turnover_limit_pct + 1e-9])
    res.add("a plan above its band is never recommended",
            [f"starter {lv}" for lv, p in plans.items() if p.recommended and p.risk and p.risk.band.get("label") == "above"]
            + [f"stock {o.kind}" for o in sp.options if o.recommended and o.band_label == "above"]
            + [f"portfolio {c.kind}" for c in pp.candidates if c.recommended and c.band_label == "above"])
    res.skip("the explanation check and its template fallback", "no explanation is written with --database")
    vals = [vols[lv] for lv in RISK]
    ok = all(v is not None for v in vals) and vals[0] <= vals[1] <= vals[2]
    res.add("risk ordering conservative <= moderate <= aggressive", [] if ok else [f"volatility % {vols}"],
            "vol % " + ", ".join(str(v) for v in vals))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--database", action="store_true", help="real data, read-only, code stages only")
    ap.add_argument("--snapshot", default="demo-v5")
    ap.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 12, 8))
    args = ap.parse_args(argv)
    res, tm = Results(), Timer()
    t0 = time.perf_counter()
    try:
        if args.database:
            database(res, tm, args.snapshot, args.as_of)
        else:
            synthetic(res, tm)
    except Exception as e:                                   # a crash is a failure, with its type and message (no settings or URLs are printed)
        res.rows.append(("the run itself", "FAIL", f"{type(e).__name__}: {str(e)[:200]}"))
    tm.print()
    res.print()
    n = len(res.rows)
    bad = res.failed()
    skipped = sum(1 for _, s, _ in res.rows if s == "SKIP")
    print(f"SUMMARY: {n - bad - skipped} passed, {bad} failed, {skipped} skipped, {time.perf_counter() - t0:.1f} s "
          f"({'database, read-only, code stages only' if args.database else 'synthetic snapshot, FakeLLM'}); fakes are not a check of a real model.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
