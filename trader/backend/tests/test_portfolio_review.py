"""Prompt 8, after the final review: the real faithful pipeline behind DebateSource (FakeLLM, L0), evidence ids checked against the snapshot, the debate's
own numbers never reaching a return (honesty rule 2), the narrowed contested rule, per-check scores, a non-trading-day as_of, resolving by as_of, the reason
when no model is available, and the banned-wording scan over every other generated text."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.api.portfolio import get_evidence_key, get_market, get_store_factory, get_suggest_llm, model_off_reason
from app.core.config import get_settings
from app.db import make_engine
from app.eval.outcomes import resolve, summary
from app.faithfulness.report import CheckResult
from app.llm import FakeLLM
from app.main import create_app
from app.portfolio.builder import SuggestInputError, build_suggestion
from app.portfolio.debates import DebateSource, is_contested, summarize
from app.portfolio.jobs import JobFailed
from app.portfolio.paper import PaperBook
from app.portfolio.risk import QUESTION_IDS, questions_out, score
from app.portfolio.tables import PortfolioRepository
from app.portfolio.wording import banned_hits
from app.agents.storage import DebateRepository
from app.schemas import Prediction
from tests.debate_helpers import AS_OF as DEBATE_AS_OF, dsettings, make_debate_store
from tests.portfolio_helpers import AS_OF, debate_repo, holding, market, pred, profile, psettings, run_with, store_runs
from tests.test_debate import scripted


def test_the_real_faithful_pipeline_runs_behind_the_debate_source(tmp_path):
    store = make_debate_store(tmp_path / "store")
    s = dsettings(tmp_path)
    llm = FakeLLM(scripted(store, tmp_path))
    repo = DebateRepository(make_engine(s))
    src = DebateSource(repo, s, llm, store_factory=lambda: store)
    lk = src.get("OGDC", DEBATE_AS_OF, 2, "L0")
    assert lk.source == "new" and lk.run.status == "ok" and lk.run.faithfulness.level == "L0" and lk.run.final_prediction is not None
    assert src.model_calls == 3 and len(llm.calls) == 3 and repo.get(lk.run.run_id) is not None
    again = src.get("OGDC", DEBATE_AS_OF, 2, "L0")                  # now stored, with the current templates: no new call
    assert again.source == "stored" and again.run.run_id == lk.run.run_id and len(llm.calls) == 3
    d = summarize(lk)
    assert d.scores and set(d.scores) >= {"grounding", "alignment", "decision"} and d.final_direction == "up"


def test_built_evidence_ids_are_cited_only_if_the_snapshot_holds_them(tmp_path):
    s = psettings(tmp_path)
    repo = debate_repo(s)
    store_runs(repo, run_with("OGDC", pred("OGDC", "up", 0.8), pred("OGDC", "up", 0.8).model_copy(update={"cited_ids": ["QS-CARD-1"]})))
    src = DebateSource(repo, s, None, stored_only=True)
    m = market(s)
    m.item_ids = set()                                                # a snapshot that holds none of the constructed ids
    a = build_suggestion(profile(), m, src, s, as_of=AS_OF, tickers=["OGDC"]).actions[0]
    assert a.action == "BUY" and a.reasons[0].evidence_ids == ["QS-CARD-1"]          # the debate's own id passes through
    assert a.history.baserate_id is None and "no BASERATE item" in a.history.source
    m.item_ids = {f"OGDC-IND-{AS_OF}", f"OGDC-BASERATE-{AS_OF}-H2"}
    a = build_suggestion(profile(), m, src, s, as_of=AS_OF, tickers=["OGDC"]).actions[0]
    assert a.reasons[0].evidence_ids == ["QS-CARD-1", f"OGDC-IND-{AS_OF}", f"OGDC-BASERATE-{AS_OF}-H2"]
    assert a.history.baserate_id == f"OGDC-BASERATE-{AS_OF}-H2" and "same numbers as" in a.history.source


def test_the_debates_own_move_and_range_change_no_number(tmp_path):
    outs = []
    for k, (move, lo, hi) in enumerate(((0.3, -1.0, 1.0), (4.5, -9.0, 12.0))):
        s = psettings(tmp_path / str(k))
        repo = debate_repo(s)
        p = Prediction(ticker="OGDC", as_of=AS_OF, horizon_days=2, direction="up", expected_move_pct=move, range_low_pct=lo, range_high_pct=hi,
                       confidence=0.8, cited_ids=["X"])
        store_runs(repo, run_with("OGDC", p, p))
        sug = build_suggestion(profile(holdings=[holding("HBL", 100, 230)]), market(s), DebateSource(repo, s, None, stored_only=True), s, as_of=AS_OF,
                               tickers=["OGDC"])
        body = sug.body()
        for a in body["actions"]:
            a.pop("debate")
        outs.append({k: body[k] for k in ("actions", "portfolio", "feasibility", "warnings", "shortlist", "exclusions")})
    assert outs[0] == outs[1]


def test_contested_needs_a_call_in_another_direction_and_scores_are_kept():
    lowered = run_with("OGDC", pred("OGDC", "up", 0.7), pred("OGDC", abstained=True))           # the policy lowered an up call to a hold
    assert not is_contested(lowered)
    assert is_contested(run_with("OGDC", pred("OGDC", "up", 0.7), pred("OGDC", "down", 0.6)))
    run = run_with("OGDC", pred("OGDC", "up"), pred("OGDC", "up"))
    run.faithfulness.checks = {"grounding": CheckResult(name="grounding", available=True, level="L0", method="deterministic", definition="d", score=0.8),
                               "flip": CheckResult(name="flip", available=False, level="L2", method="model_judged", definition="d")}
    from app.portfolio.debates import Lookup
    d = summarize(Lookup(run, "stored", "r"))
    assert d.scores == {"grounding": 0.8, "flip": None} and "not used" not in d.note and "no return" in d.note


def test_a_non_trading_day_is_refused(tmp_path):
    s = psettings(tmp_path)
    saturday = date(2026, 10, 31)
    with pytest.raises(SuggestInputError, match="not a trading day"):
        build_suggestion(profile(), market(s), DebateSource(debate_repo(s), s, None, stored_only=True), s, as_of=saturday)


@pytest.fixture
def api(tmp_path):
    s = psettings(tmp_path)
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    m = market(s)
    app.dependency_overrides[get_market] = lambda: m
    app.dependency_overrides[get_store_factory] = lambda: (lambda: object())
    app.dependency_overrides[get_evidence_key] = lambda: None          # evidence of stored runs not checked here (tests/test_suggest_evidence.py)
    c = TestClient(app)
    c.s, c.m, c.app = s, m, app
    return c


def test_api_non_trading_day_resolve_by_as_of_and_the_off_reason(api):
    assert api.post("/suggest", json={"as_of": "2026-10-31"}).status_code == 422
    store_runs(debate_repo(api.s), run_with("PPL", pred("PPL", "up", 0.8), pred("PPL", "up", 0.8)))
    jobs = [api.post("/suggest", json={"as_of": str(AS_OF), "tickers": t}).json()["job"]["job_id"] for t in (["PPL"], ["OGDC"])]
    sids = [api.app.state.jobs.wait(j).suggestion_id for j in jobs]
    sug = api.get(f"/suggestions/{sids[1]}").json()["suggestion"]
    assert "LLM_PROVIDER is 'fake'" in sug["actions"][0]["reasons"][0]["text"]
    r = api.post("/outcomes/resolve", json={"as_of": str(AS_OF)})
    assert r.status_code == 200 and len(r.json()["outcomes"]) == 2 and r.json()["refused"] == []
    assert api.post("/outcomes/resolve", json={}).status_code == 422
    assert api.post("/outcomes/resolve", json={"as_of": str(AS_OF), "suggestion_id": sids[0]}).status_code == 422
    assert api.post("/outcomes/resolve", json={"as_of": "2026-01-02"}).status_code == 404
    assert model_off_reason(api.s) == "LLM_PROVIDER is 'fake'"
    assert "SUGGEST_STORED_ONLY" in model_off_reason(api.s.model_copy(update={"llm_provider": "groq", "suggest_stored_only": True}))
    assert "cannot be used" in model_off_reason(api.s.model_copy(update={"llm_provider": "groq", "llm_model": ""}))


def test_no_banned_wording_in_any_other_generated_text(tmp_path):
    s = psettings(tmp_path)
    repo = debate_repo(s)
    store_runs(repo, run_with("PPL", pred("PPL", "up", 0.8), pred("PPL", "up", 0.8)))
    m = market(s)
    sug = build_suggestion(profile(holdings=[holding("HBL", 100, 230)]), m, DebateSource(repo, s, None, stored_only=True), s, as_of=AS_OF,
                           tickers=["PPL", "OGDC"])
    eng = make_engine(s)
    prepo = PortfolioRepository(eng)
    prepo.save_suggestion(sug)
    out = resolve(sug, m, s, repo, prepo)
    paper = PaperBook(eng, m, s).accept(sug)
    texts = [questions_out(), score({q: 0 for q in QUESTION_IDS}).model_dump(), score({q: 3 for q in QUESTION_IDS}).model_dump(), out, paper,
             summary(prepo.list_suggestions()), str(JobFailed("the model stopped: x. A suggestion was still built", "quota_exhausted"))]
    assert banned_hits(texts) == []
