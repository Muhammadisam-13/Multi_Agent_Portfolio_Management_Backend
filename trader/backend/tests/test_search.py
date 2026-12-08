"""The two search bars (D42): the rules router (data lookup vs analysis), the data lookup (dated facts built by code, no look-ahead, ticker
isolation, the model's answer checked against the ids it was shown, model knowledge kept apart), and the endpoints POST /route and POST /lookup,
including the redirect of an analysis question that spends no model call, and a lookup answered through the Codex and Claude CLI clients."""

import pytest
from fastapi.testclient import TestClient

from app.api.evidence import get_evidence_store
from app.api.search import get_lookup_llm
from app.core.config import get_settings
from app.llm import FakeLLM, RateLimited
from app.main import create_app
from app.search.lookup import LookupAnswer, LookupClaim, run_lookup
from app.search.router import find_tickers, route_question
from tests.debate_helpers import AS_OF, dsettings, make_debate_store
from tests.test_cli_backends import cli_client


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_debate_store(tmp_path_factory.mktemp("search-store"))


# --- the router --------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, route", [
    ("What was the closing price of OGDC last week?", "lookup"),
    ("OGDC price on 2026-10-20", "lookup"),
    ("When did HBL announce its dividend?", "lookup"),
    ("volume of Oil and Gas Development yesterday", "lookup"),
    ("OGDC", "lookup"),
    ("Should I sell OGDC?", "analysis"),
    ("According to my stocks, what should I do?", "analysis"),
    ("Will OGDC rise next week?", "analysis"),
    ("Is HBL a good buy at this price?", "analysis"),
    ("Why did OGDC fall on Monday?", "analysis"),
    ("what is happening in the market", "analysis"),
])
def test_the_router(text, route):
    assert route_question(text).route == route


def test_the_router_finds_stocks_dates_and_windows():
    d = route_question("OGDCL and HBL closes between 2026-10-01 and 2026-10-09, last 3 weeks")
    assert d.tickers == ["OGDC", "HBL"] and [str(x) for x in d.dates] == ["2026-10-01", "2026-10-09"] and d.window_days == 15
    assert find_tickers("I had good luck today") == []            # LUCK only in capitals; a company name needs 4+ letters
    assert find_tickers("whats ogdc closing price in the last 3 days") == ["OGDC"]      # a ticker typed in lower case still counts
    assert find_tickers("hbl vs Hubc") == ["HBL", "HUBC"] and find_tickers("LUCK price") == ["LUCK"]
    assert route_question("Should I buy OGDC?").reason == "The question asks what to do and asks about buying, selling or holding: that needs the debate and the faithfulness checks."


# --- the lookup ----------------------------------------------------------------------------------------------------------------------

def test_facts_only_are_dated_sourced_and_never_after_as_of(store):
    r = run_lookup(store, "OGDC price last 5 days", "OGDC", "Oil & Gas Development Company Limited", AS_OF, 5, None)
    assert len(r.prices) == 5 and all(p.date <= AS_OF and p.id.startswith("OGDC-PRICE-") and p.source for p in r.prices)
    assert r.prices[-1].date == max(p.date for p in r.prices) and r.answer is None
    assert f"[{r.prices[-1].id}]" in r.summary and "closed at" in r.summary
    assert all(i.date <= AS_OF for i in r.items) and "OGDC-ANN-999" not in {i.id for i in r.items}      # dated 2026-11-10, after as_of
    assert not any(i.id.startswith("HBL") for i in r.items)                                            # ticker isolation


def test_a_date_in_the_question_adds_that_day(store):
    early = AS_OF.replace(month=8, day=5)
    r = run_lookup(store, "x", "OGDC", "OGDC", AS_OF, 3, None, around=[early])
    assert any(abs((p.date - early).days) <= 4 for p in r.prices) and len(r.prices) > 3


def test_the_model_answer_is_checked_against_the_ids_it_was_shown(store):
    def answer(system, user, schema):
        first = user.split("[")[1].split("]")[0]
        return LookupAnswer(answer="It closed higher.", claims=[LookupClaim(text="Close was X.", evidence_ids=[first, "OGDC-PRICE-2030-01-01"])],
                            general_knowledge=["OGDC explores for oil and gas."])
    llm = FakeLLM([answer, answer])
    r = run_lookup(store, "q", "OGDC", "OGDC", AS_OF, 5, llm)
    assert r.answer == "It closed higher." and r.claims[0].unverified_ids == ["OGDC-PRICE-2030-01-01"] and len(r.claims[0].evidence_ids) == 1
    assert r.general_knowledge == ["OGDC explores for oil and gas."]
    assert "Nothing after this date" in llm.calls[0][1] and "advice" in llm.calls[0][0]
    assert run_lookup(store, "q", "OGDC", "OGDC", AS_OF, 5, llm, allow_model_knowledge=False).general_knowledge == []


def test_a_model_failure_keeps_the_facts(store):
    r = run_lookup(store, "q", "OGDC", "OGDC", AS_OF, 5, FakeLLM([RateLimited("limit", "codex_cli")]))
    assert r.answer is None and "limit" in r.model_error and len(r.prices) == 5


@pytest.mark.parametrize("kind", ["codex", "claude"])
def test_a_lookup_through_each_cli_client(store, kind):
    answer = LookupAnswer(answer="From the data.", claims=[LookupClaim(text="See the prices.", evidence_ids=[])])
    llm, runner = cli_client(kind, [answer])
    r = run_lookup(store, "OGDC close", "OGDC", "OGDC", AS_OF, 5, llm)
    assert r.answer == "From the data." and r.provider == f"{kind}_cli" and len(runner.commands) == 1


# --- the API ---------------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def api(store, tmp_path):
    st = dsettings(tmp_path)
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    app.dependency_overrides[get_evidence_store] = lambda: store
    client = TestClient(app)
    client.the_app = app
    return client


def test_post_route(api):
    r = api.post("/route", json={"text": "Should I trim my OGDC?"})
    assert r.status_code == 200 and r.json()["route"] == "analysis" and r.json()["tickers"] == ["OGDC"]


def test_an_analysis_question_is_redirected_without_a_model_call(api):
    api.the_app.dependency_overrides[get_lookup_llm] = lambda: (lambda b: pytest.fail("no model call on a redirect"))
    r = api.post("/lookup", json={"text": "Should I sell OGDC?", "backend": "codex"})
    assert r.status_code == 200 and r.json()["redirect"] == "analysis" and r.json()["result"] is None


def test_force_and_the_fake_provider_give_the_facts_only(api):
    r = api.post("/lookup", json={"text": "Should I sell OGDC?", "force": True, "as_of": str(AS_OF)})
    body = r.json()
    assert r.status_code == 200 and body["redirect"] is None and body["result"]["answer"] is None and "fake" in body["model_note"]
    assert body["result"]["prices"] and "This is AI" in body["warning"]


def test_a_lookup_on_the_chosen_backend(api, store):
    chosen = []

    def factory(backend):
        chosen.append(backend)
        return cli_client("codex", [LookupAnswer(answer="Closed at the last price shown.", general_knowledge=["An E&P company."])])[0]
    api.the_app.dependency_overrides[get_lookup_llm] = lambda: factory
    r = api.post("/lookup", json={"text": "OGDC closing price last 3 days", "backend": "codex", "as_of": str(AS_OF)})
    body = r.json()["result"]
    assert r.status_code == 200 and chosen == ["codex"] and body["provider"] == "codex_cli" and body["window_days"] == 3
    assert body["general_knowledge"] == ["An E&P company."] and "not from our dated data" in r.json()["note"]


def test_lookup_passes_the_codex_effort_on(api):
    seen = []

    def factory(backend, effort=None):
        seen.append((backend, effort))
        return cli_client("codex", [LookupAnswer(answer="Closed at the last price shown.", general_knowledge=[])], effort=effort or "")[0]
    api.the_app.dependency_overrides[get_lookup_llm] = lambda: factory
    r = api.post("/lookup", json={"text": "OGDC closing price last 3 days", "backend": "codex", "effort": "low", "as_of": str(AS_OF)})
    assert r.status_code == 200 and seen == [("codex", "low")] and r.json()["result"]["model"] == "default (effort low)"
    assert api.post("/lookup", json={"text": "OGDC price", "effort": "turbo"}).status_code == 422


def test_lookup_errors(api):
    assert api.post("/lookup", json={"text": "price yesterday"}).status_code == 422          # no stock named
    assert api.post("/lookup", json={"text": "price", "ticker": "ZZZZ"}).status_code == 404
    assert api.post("/lookup", json={"text": "OGDC price", "as_of": "2030-01-01"}).status_code == 422
