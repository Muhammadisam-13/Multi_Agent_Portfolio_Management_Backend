"""POST /debate with `faithful` and `level`, GET /debate/{run_id}/faithfulness, the list summary's faithfulness fields; scripted model, synthetic store."""

import pytest
from fastapi.testclient import TestClient

from app.api.debate import get_debate_llm
from app.api.evidence import get_evidence_store
from app.core.config import get_settings
from app.llm import FakeLLM
from app.main import create_app
from tests.debate_helpers import AS_OF, bear_arg, bull_arg, context, dsettings, judge_dec, make_debate_store
from tests.faith_helpers import support


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("api-faith-store"))


@pytest.fixture
def api(store, tmp_path):
    st = dsettings(tmp_path)
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    app.dependency_overrides[get_evidence_store] = lambda: store
    ctx = context(store, tmp_path)
    holder = {"llm": FakeLLM([bull_arg(ctx), bear_arg(ctx), judge_dec(ctx), support({"B1": "supported", "B2": "partly", "R1": "partly", "R2": "supported"})])}
    app.dependency_overrides[get_debate_llm] = lambda: holder["llm"]
    client = TestClient(app)
    client.holder, client.ctx = holder, ctx
    return client


BODY = {"ticker": "OGDC", "as_of": str(AS_OF), "horizon_days": 2}


def test_a_debate_is_faithful_by_default_at_the_configured_level(api):
    r = api.post("/debate", json=BODY)
    assert r.status_code == 200
    run = r.json()["run"]
    rep = run["faithfulness"]
    assert rep["level"] == "L1" and rep["composite"] == pytest.approx(0.8) and set(rep["checks"]) == {"grounding", "alignment", "decision"}
    assert run["plain_prediction"] == run["prediction"] and run["final_prediction"] == run["prediction"] and rep["final_prediction"] == run["prediction"]
    assert rep["checks"]["grounding"]["method"] == "mixed" and rep["checks"]["grounding"]["definition"] and rep["checks"]["grounding"]["issues"]
    assert "never more confident than the plain one" in r.json()["note"] and "some picks will lose" in r.json()["note"]
    assert len(api.holder["llm"].calls) == 4
    got = api.get(f"/debate/{run['run_id']}/faithfulness")
    assert got.status_code == 200 and got.json()["report"] == rep and got.json()["run_id"] == run["run_id"] and "This is AI" in got.json()["warning"]
    lst = api.get("/debates").json()["runs"][0]
    assert lst["faith_level"] == "L1" and lst["faith_contested"] is False and lst["faith_composite"] == pytest.approx(0.8) and lst["final_direction"] == "up" and lst["final_abstained"] is False
    assert lst["final_confidence"] == 0.55


def test_level_can_be_chosen_per_request(api):
    r = api.post("/debate", json={**BODY, "level": "L0"})
    assert r.status_code == 200 and r.json()["run"]["faithfulness"]["level"] == "L0" and len(api.holder["llm"].calls) == 3      # no claim-support call at L0
    assert api.post("/debate", json={**BODY, "level": "L3"}).status_code == 422
    assert api.post("/debate", json={**BODY, "faithful": "maybe"}).status_code == 422


def test_a_plain_debate_has_no_report_and_its_faithfulness_endpoint_says_so(api):
    r = api.post("/debate", json={**BODY, "faithful": False})
    assert r.status_code == 200
    run = r.json()["run"]
    assert run["faithfulness"] is None and run["final_prediction"] is None and run["plain_prediction"] == run["prediction"]
    assert "shape only" in r.json()["note"] and len(api.holder["llm"].calls) == 3
    got = api.get(f"/debate/{run['run_id']}/faithfulness")
    assert got.status_code == 404 and "no faithfulness report" in got.json()["detail"] and "app.faithfulness.apply" in got.json()["detail"]
    assert api.get("/debate/nope/faithfulness").status_code == 404
    lst = api.get("/debates").json()["runs"][0]
    assert lst["faith_level"] is None and lst["final_direction"] is None


def test_the_policy_shows_in_the_api_answer(api):
    ctx = api.ctx
    api.holder["llm"] = FakeLLM([bull_arg(ctx), bear_arg(ctx), judge_dec(ctx, claims=("B1",)), judge_dec(ctx, claims=("R1",))])
    r = api.post("/debate", json={**BODY, "level": "L0"})
    assert r.status_code == 200
    run = r.json()["run"]
    assert run["prediction"]["direction"] == "up" and run["final_prediction"]["abstained"] is True and run["final_prediction"]["confidence"] == 0
    rep = run["faithfulness"]
    assert rep["retry_used"] and rep["retry"]["role"] == "judge" and any("hold: not enough reliable evidence" in a for a in rep["actions"])
    assert rep["checks"]["alignment"]["issues"][0]["code"] == "verdict_missing"
