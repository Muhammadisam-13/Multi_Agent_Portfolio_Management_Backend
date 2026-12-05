"""Records sample debate runs for the Flutter app's tests (D40): real FaithfulTrader API responses, made with a scripted fake model on the synthetic
Mizan snapshot of the bridge tests. No network, no GPU, no real data. Not a test (pytest does not collect it); run it from trader/backend:

    python -m tests.record_flutter_samples <out-folder>

It writes one JSON file per case: {"case", "request", "status", "body"} for POST /debate, plus GET /debate/{id}/faithfulness for the ok run, and
(D42) POST /route and POST /lookup: a data answer with a scripted model answer, a redirect, the facts with no model, and the errors. The
`prompts` and `templates` fields of a run (the full prompt texts, tens of kilobytes) and the raw model outputs inside `calls` are cut to keep the files
small; every other field is exactly what the API sent. The Flutter app does not read the cut fields."""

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


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "flutter-samples"))
