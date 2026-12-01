"""LLM rubric scorer with FakeLLM only: batches, per-item cache, hard budget (the LLM is never called once it is used up),
quote check, errors that stop the run, and that the pipeline sends only unclassified items and news."""

from datetime import date

import pytest

from app.data.qual.scoring.llm_rubric import LLMBudget, RubricBatch, RubricInput, quote_ok, score_items
from app.data.qual.scoring.pipeline import score_evidence
from app.data.tickers import load_universe
from app.llm import FakeLLM, QuotaExhausted
from app.schemas import MACRO
from tests.signals_helpers import ann, calendar, make_settings, news

D = date(2026, 11, 12)


def answer(lid: str, quote: str, direction: float = 0.5, event_type: str = "macro_or_policy") -> dict:
    return {"id": lid, "event_type": event_type, "direction": direction, "magnitude": 2, "relevance": 0.7, "uncertainty": 0.1,
            "quote": quote, "reason": f'It says "{quote}".'}


def inputs(n: int) -> list[RubricInput]:
    return [RubricInput(f"MACRO-NEWS-{k}", MACRO, "the Pakistani stock market", f"Headline number {k} says reserves rise") for k in range(n)]


def test_batches_are_sent_and_answers_mapped_back_to_our_ids(tmp_path):
    fake = FakeLLM([{"items": [answer("i1", "reserves rise"), answer("i2", "Headline number 1")]},
                    {"items": [answer("i1", "number 2 says")]}])
    run = score_items(fake, inputs(3), LLMBudget(10, 100000), tmp_path, batch_size=2)
    assert len(fake.calls) == 2 and set(run.scores) == {"MACRO-NEWS-0", "MACRO-NEWS-1", "MACRO-NEWS-2"}
    assert run.scores["MACRO-NEWS-0"].id == "MACRO-NEWS-0" and fake.calls[0][2] is RubricBatch
    assert "MARKET" in fake.calls[0][1] and "Headline number 0" in fake.calls[0][1]


def test_each_item_is_cached_so_a_second_run_makes_no_call(tmp_path):
    first = FakeLLM([{"items": [answer("i1", "reserves rise")]}])
    score_items(first, inputs(1), LLMBudget(10, 100000), tmp_path)
    again = FakeLLM([])                                       # any call would fail the test
    run = score_items(again, inputs(1), LLMBudget(10, 100000), tmp_path)
    assert again.calls == [] and run.cached == 1 and run.scores["MACRO-NEWS-0"].direction == 0.5


def test_call_budget_stops_the_run_and_says_why(tmp_path):
    fake = FakeLLM([{"items": [answer("i1", "reserves rise")]}])
    run = score_items(fake, inputs(3), LLMBudget(max_calls=1, max_tokens=100000), tmp_path, batch_size=1)
    assert len(fake.calls) == 1 and len(run.scores) == 1
    assert all(run.rejected[k] == "budget" and "call budget" in run.detail[k] for k in ("MACRO-NEWS-1", "MACRO-NEWS-2"))


def test_token_budget_is_checked_before_the_call_so_the_llm_is_never_called(tmp_path):
    fake = FakeLLM([])
    budget = LLMBudget(max_calls=10, max_tokens=50)            # one batch is estimated far above 50 tokens
    run = score_items(fake, inputs(2), budget, tmp_path)
    assert fake.calls == [] and budget.calls == 0 and "token budget" in budget.stopped and len(run.rejected) == 2


def test_an_exhausted_budget_means_no_call_at_all(tmp_path):
    fake = FakeLLM([])
    budget = LLMBudget(max_calls=0, max_tokens=100000)
    score_items(fake, inputs(2), budget, tmp_path)
    assert fake.calls == []


def test_fake_llm_reports_no_tokens_so_the_estimate_is_counted(tmp_path):
    budget = LLMBudget(10, 100000)
    score_items(FakeLLM([{"items": [answer("i1", "reserves rise")]}]), inputs(1), budget, tmp_path)
    assert budget.tokens > 2400                                  # input estimate plus the largest answer allowed


def test_a_quote_that_is_not_in_the_text_rejects_the_answer(tmp_path):
    fake = FakeLLM([{"items": [answer("i1", "oil prices crash"), answer("i9", "reserves rise")]}])
    run = score_items(fake, inputs(1), LLMBudget(10, 100000), tmp_path)
    assert run.scores == {} and run.rejected["MACRO-NEWS-0"] == "quote_mismatch" and "quote not found" in run.detail["MACRO-NEWS-0"]
    assert quote_ok("RESERVES  rise", "Headline says reserves rise") and not quote_ok("", "x")


def test_provider_quota_stops_the_run_and_invalid_output_skips_a_batch(tmp_path):
    fake = FakeLLM([QuotaExhausted("daily tokens used", "fake")])
    budget = LLMBudget(10, 100000)
    run = score_items(fake, inputs(3), budget, tmp_path, batch_size=1)
    assert len(fake.calls) == 1 and budget.stopped.startswith("QuotaExhausted") and len(run.rejected) == 3
    bad = FakeLLM([{"items": "nope"}, {"items": [answer("i1", "number 1")]}])
    run = score_items(bad, inputs(2), LLMBudget(10, 100000), tmp_path / "b", batch_size=1)
    assert "invalid" in run.rejected["MACRO-NEWS-0"] and "MACRO-NEWS-1" in run.scores


def test_pipeline_sends_only_unclassified_announcements_and_news_and_uses_the_answer(tmp_path):
    st = make_settings(tmp_path)
    items = [ann("OGDC", D, "Board Meeting", "1"), ann("OGDC", D, "Material Information", "2"),
             news(MACRO, D, "Talks with lenders end without deal", "n1")]
    # items go in publication order: the 09:00 headline is i1, the 10:00 announcement i2
    fake = FakeLLM([{"items": [answer("i1", "without deal", -0.5, "macro_or_policy"), answer("i2", "Material Information", 0.0, "other")]}])
    run = score_evidence(items, st, calendar(), load_universe(), llm=fake, build_end=D)
    assert len(fake.calls) == 1 and "Board Meeting" not in fake.calls[0][1]
    ev = {e.source_item_id: e for e in run.events}
    assert ev["OGDC-ANN-2"].classified_by == "llm" and ev["OGDC-ANN-2"].rule == "llm_rubric"
    assert ev["MACRO-NEWS-n1"].classified_by == "llm" and ev["MACRO-NEWS-n1"].scores[-1].scorer == "llm"
    assert ev["OGDC-ANN-1"].classified_by == "rules" and all(s.scorer != "llm" for s in ev["OGDC-ANN-1"].scores)


def test_pipeline_never_calls_the_llm_for_history_or_when_budget_is_zero(tmp_path):
    st = make_settings(tmp_path, qual_llm_max_calls=0)
    items = [news(MACRO, D, "Talks end", "n1"), ann("OGDC", date(2019, 3, 1), "Material Information", "2")]
    fake = FakeLLM([])
    run = score_evidence(items, st, calendar("2019-01-01", "2026-12-31"), load_universe(), llm=fake, build_end=D)
    assert fake.calls == [] and run.llm_requested == 1                      # the 2019 item is history: rules only
    ev = {e.source_item_id: e for e in run.events}
    assert ev["OGDC-ANN-2"].classified_by == "default" and ev["OGDC-ANN-2"].event_type == "other"
    assert any(f.startswith("llm_not_scored") for f in ev["MACRO-NEWS-n1"].flags)


@pytest.mark.parametrize("bad", [{"items": [answer("i1", "x") | {"direction": 2}]}, {"items": [answer("i1", "x") | {"event_type": "weather"}]}])
def test_schema_rejects_out_of_range_answers(tmp_path, bad):
    run = score_items(FakeLLM([bad]), inputs(1), LLMBudget(10, 100000), tmp_path)
    assert run.scores == {} and "invalid" in run.rejected["MACRO-NEWS-0"]


def test_a_shortened_quote_passes_only_if_every_fragment_is_in_the_text_in_order():
    text = "The government on Friday slashed the price of petrol by Rs8 per litre for the next fortnight"
    assert quote_ok("The government ... slashed the price of petrol by Rs8", text)
    assert quote_ok("The government … for the next fortnight", text)
    assert not quote_ok("slashed the price ... The government", text)          # wrong order
    assert not quote_ok("The government ... raised the price", text)            # a fragment that is not there
    assert not quote_ok("...", text)
    assert quote_ok("Uzbekistan approved", "Uzbek\xadistan approved 184 firms") and quote_ok("Chashma-5", "Chashma‑5 plant")
