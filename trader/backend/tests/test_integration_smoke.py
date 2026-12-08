"""Smoke test of the integrated backend (D40): Isam's Mizan API (`api/` at the repo root) and the FaithfulTrader API (`trader/backend/app`)
both start on the SAME Mizan snapshot with fake models, and the routes the apps use answer: /health on both, Mizan's POST /ask, a debate with the
faithfulness layer, and GET /debate/{id}/faithfulness. No network, no GPU; the scripted fakes stand in for Qwen3-8B on Ollama."""

from pathlib import Path
import json

import pytest
from fastapi.testclient import TestClient

from app.api.debate import get_debate_llm
from app.core.config import get_settings
from app.llm import FakeLLM
from app.main import create_app as create_trader_app
from tests.mizan_bridge_helpers import AS_OF, FUTURE_ANN, MIZAN_ROOT, bsettings, write_mizan_snapshot
from tests.test_bridge_mizan import scripted

import api.config                                         # noqa: E402
api.config.ENV_FILE = Path(__file__).parent / "no-such.env"   # never read the real .env (it may point at the real database)
from api.config import Settings as MizanSettings          # noqa: E402  (repo root put on the path by the helpers)
from api.main import create_app as create_mizan_app      # noqa: E402
from mizan.llm.fake import FakeLLM as MizanFakeLLM       # noqa: E402

WARNING = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."


@pytest.fixture(scope="module")
def snaps(tmp_path_factory):
    root = tmp_path_factory.mktemp("shared-snapshots")
    write_mizan_snapshot(root, "shared")
    return root


@pytest.fixture
def mizan(snaps, tmp_path):
    grounded = {"answer": "OGDC declared a final cash dividend of 4.00 PKR per share.",
                "claims": [{"text": "The final cash dividend was 4.00 PKR per share.", "evidence_ids": ["OGDC-RES-2026-09-25"]}],
                "insufficient_evidence": False}
    st = MizanSettings(snapshot="shared", snapshots_dir=snaps, cache_dir=tmp_path / "cache",
                       ticker_names_path=MIZAN_ROOT / "data" / "ticker_names.json")
    return TestClient(create_mizan_app(st, llm=MizanFakeLLM(replies=[json.dumps(grounded)])))


@pytest.fixture
def trader(snaps, tmp_path):
    st = bsettings(tmp_path, snaps, mizan_snapshot_name="shared")
    app = create_trader_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    store = None

    def llm():
        nonlocal store
        from app.bridge.mizan import load_mizan_store
        store = store or load_mizan_store(st)
        _, responses = scripted(store, tmp_path)
        return FakeLLM(responses)

    app.dependency_overrides[get_debate_llm] = llm
    return TestClient(app)


def test_both_apps_report_health(mizan, trader):
    m = mizan.get("/health")
    assert m.status_code == 200 and m.json()["status"] == "ok"
    t = trader.get("/health")
    assert t.status_code == 200 and t.json()["status"] == "ok" and t.json()["snapshot_name"] == "mizan:shared"


def test_mizan_ask_answers_from_the_shared_snapshot(mizan):
    r = mizan.post("/ask", json={"ticker": "OGDC", "as_of": str(AS_OF), "question": "What dividend did OGDC declare?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["cited_ids"] == ["OGDC-RES-2026-09-25"] and FUTURE_ANN not in {i["id"] for i in body["evidence"]}


def test_trader_serves_the_mizan_snapshot_through_the_bridge(trader):
    r = trader.get("/tickers/OGDC/bundle", params={"as_of": str(AS_OF)})
    assert r.status_code == 200, r.text
    ids = json.dumps(r.json())
    assert "OGDC-RES-2026-09-25" in ids and FUTURE_ANN not in ids and "HBL-ANN" not in ids


def test_a_faithful_debate_and_its_report_on_the_shared_snapshot(trader):
    r = trader.post("/debate", json={"ticker": "OGDC", "as_of": str(AS_OF), "horizon_days": 2, "faithful": True, "level": "L0"})
    assert r.status_code == 200, r.text
    body = r.json()
    run = body["run"]
    assert body["warning"] == WARNING and run["status"] == "ok" and run["snapshot"] == "mizan:shared"
    assert FUTURE_ANN not in run["context_ids"]
    f = trader.get(f"/debate/{run['run_id']}/faithfulness")
    assert f.status_code == 200, f.text
    assert f.json()["report"]["level"] == "L0" and f.json()["warning"] == WARNING


def test_a_missing_mizan_snapshot_is_a_readable_503(tmp_path):
    st = bsettings(tmp_path, tmp_path / "nothing-here")
    app = create_trader_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    r = TestClient(app).post("/debate", json={"ticker": "OGDC", "horizon_days": 2})
    assert r.status_code == 503 and "no usable Mizan snapshot" in r.json()["detail"]
