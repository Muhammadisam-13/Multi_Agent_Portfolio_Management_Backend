"""The checked explanation of a starter plan (app/advisor/explain.py, B3b, D49): the code check of numbers, dates and ids, and the template fallback.
Synthetic prices; FakeLLM only."""

import pytest

from app.advisor.explain import ExplanationReply, check, explain, facts, template
from app.advisor.starter import build_starter
from app.advisor.starter_schemas import DebateView, StarterRequest
from app.core.config import Settings
from app.llm import FakeLLM
from app.llm.base import BadOutput
from tests.test_advisor_starter_api import END, make_data

LINES = ["PLAN: PKR 1,000,000.00 at the moderate risk level, as of 2026-12-08; 8 picks.",
         "PICK OGDC (Oil and Gas): 12 lots, 15.85 % of the amount; scorecard OGDC-SCORE-2026-12-08; debate run " + "a" * 32 + ".",
         "OUTCOMES: 80 % of resampled outcomes were between -12.40 % and 18.20 %."]


@pytest.mark.parametrize("text", ["OGDC is 15.85 % of PKR 1,000,000.00.", "OGDC is about 15.9 %, or 16 %.", "Between 12.4 % and 18.2 % (80 %).",
                                  "As of 2026-12-08, see OGDC-SCORE-2026-12-08 and run " + "a" * 32 + "; 8 picks."])
def test_numbers_rounded_from_the_sheet_dates_and_ids_on_it_pass(text):
    c = check(text, ["OGDC-SCORE-2026-12-08"], LINES, 120)
    assert c.passed, c.problems


@pytest.mark.parametrize("text, cited, problem", [
    ("OGDC is 17 % of the amount.", [], "number(s) not in the plan: 17"),
    ("OGDC is 15.7 %.", [], "number(s) not in the plan: 15.7"),                     # 15.85 at one decimal is 15.8 or 15.9 (a half), never 15.7
    ("It closed at 230.50 on 2026-12-08.", [], "number(s) not in the plan: 230.50"),
    ("Since 2026-01-01 it rose.", [], "date(s) not in the plan: 2026-01-01"),
    ("See HBL-SCORE-2026-12-08.", [], "id(s) not in the plan: HBL-SCORE-2026-12-08"),
    ("Fine.", ["b" * 32], "cites id(s) not in the plan"),
    ("This is risk-free.", [], "banned wording"),
    ("", [], "the text is empty"),
    ("word " * 200, [], "more than the limit")])
def test_anything_not_on_the_sheet_fails(text, cited, problem):
    c = check(text, cited, LINES, 120)
    assert not c.passed and any(problem in p for p in c.problems), c.problems


@pytest.fixture(scope="module")
def data():
    return make_data(Settings(_env_file=None))


def req(**kw):
    base = dict(amount_pkr=1_000_000, risk_level="moderate", goal="balanced", horizon="1_3y", experience="beginner", as_of=END)
    base.update(kw)
    return StarterRequest(**base)


def _plans(data):
    plain = build_starter(req(), data)
    first = plain.picks[0].ticker
    swapped = build_starter(req(), data, {first: DebateView(direction="down", composite=0.8, run_id="c" * 32, as_of=END)})
    debated = build_starter(req(), data, {p.ticker: DebateView(direction="up", composite=0.9, run_id=f"{i:032x}", as_of=END)
                                          for i, p in enumerate(plain.picks)})
    no_retry = Settings(_env_file=None, advisor_starter_vol_retry=False)
    not_rec = build_starter(req(goal="stability"), make_data(no_retry))
    empty = build_starter(req(avoid=sorted(data.universe.tickers())), data)
    small = build_starter(req(amount_pkr=60_000, risk_level="aggressive"), data)
    return {"plain": plain, "swapped": swapped, "debated": debated, "not_recommended": not_rec, "empty": empty, "small": small}


def test_the_template_passes_the_check_for_every_kind_of_plan(data):
    plans = _plans(data)
    assert not plans["not_recommended"].recommended and plans["empty"].status == "empty" and plans["swapped"].swaps
    for name, p in plans.items():
        text, ids = template(p)
        c = check(text, ids, facts(p), 10_000)
        assert c.passed, (name, c.problems)
        assert text.endswith("Some picks will lose money, and the portfolio as a whole can lose too. Returns are historical averages with ranges, "
                             "fees included; they are not forecasts.")
    assert template(plans["not_recommended"])[0].startswith("Not recommended")
    assert "was swapped out" in template(plans["swapped"])[0] and "Debated and checked" in template(plans["debated"])[0]


def test_the_sheet_carries_the_debate_runs_and_dates_of_every_number(data):
    plans = _plans(data)
    lines = facts(plans["debated"])
    assert any("debate run 0000" in x for x in lines) and all(END.isoformat() in x for x in lines if x.startswith("PICK "))
    assert any(x.startswith("SWAPPED OUT ") and "c" * 32 in x for x in facts(plans["swapped"]))


def test_explain_uses_one_call_and_a_bad_output_falls_back(data):
    p = build_starter(req(), data)
    llm = FakeLLM([BadOutput("not json")])
    ex = explain(p, llm, 120)
    assert ex.source == "template" and "the model call failed" in ex.model_error and len(llm.calls) == 1
    ok = FakeLLM([ExplanationReply(text=f"{p.picks[0].ticker} is one of {len(p.picks)} picks. Some picks will lose money.", cited_ids=[])])
    ex = explain(p, ok, 120)
    assert ex.source == "model" and ex.check.passed and ex.provider == "fake"
    ex = explain(p, None, 120, "LLM_PROVIDER is 'fake'")
    assert ex.source == "template" and ex.model_error == "LLM_PROVIDER is 'fake'"
