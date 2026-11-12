"""Leak checks from the final review of Prompt 4b: novelty never looks forward, an LLM answer does not depend on the build date,
PSX status tags added after posting never reach the scored text, real scorer disagreement lowers the weight, and the summary item."""

from datetime import date, timedelta

import pytest

from app.data.qual.psx_announcements import parse_announcements_page, row_to_item
from app.data.qual.scoring.pipeline import score_evidence
from app.data.tickers import load_universe
from app.llm import FakeLLM
from app.schemas import MACRO, EvidenceBundle
from app.signals.cards import summary_to_item
from tests.signals_helpers import ann, calendar, filing, make_settings, news
from tests.test_signals_cards import build_store

D = date(2026, 10, 22)


def test_a_later_results_row_never_lowers_an_earlier_announcements_novelty():
    st, cal, u = make_settings(), calendar(), load_universe()
    a = ann("HBL", D, "Financial Results for the Nine Months Ended September 30, 2026", "9", hh=10)
    f = filing("HBL", D + timedelta(days=1), date(2026, 9, 30), "IIIQ", 36.8)
    alone = {e.source_item_id: e for e in score_evidence([a], st, cal, u).events}
    both = {e.source_item_id: e for e in score_evidence([a, f], st, cal, u).events}
    assert both["HBL-ANN-9"].model_dump() == alone["HBL-ANN-9"].model_dump()          # as known on D, unchanged by D+1
    assert both[f.id].novelty == 0.0 and both[f.id].linked_to == "HBL-ANN-9|results"


def test_cards_for_d_are_the_same_from_stores_built_to_d_and_to_d_plus_one(tmp_path):
    a = ann("HBL", D, "Financial Results for the Nine Months Ended September 30, 2026", "9", hh=10)
    f = filing("HBL", D + timedelta(days=1), date(2026, 9, 30), "IIIQ", 36.8)
    _, s1, _ = build_store(tmp_path / "a", extra=[a], end=D)
    _, s2, _ = build_store(tmp_path / "b", extra=[a, f], end=D + timedelta(days=1))
    c1 = [c.model_dump(exclude={"id"}) for c in s1.cards("HBL", D, limit=100)]
    c2 = [c.model_dump(exclude={"id"}) for c in s2.cards("HBL", D, limit=100)]
    assert c1 == c2


def test_a_cached_llm_answer_is_used_by_a_later_build_without_a_new_call(tmp_path):
    st = make_settings(tmp_path, llm_model="fake-model")
    item = news(MACRO, D, "Talks with lenders end without deal", "n1")
    ans = {"items": [{"id": "i1", "event_type": "macro_or_policy", "direction": -0.5, "magnitude": 2, "relevance": 0.8, "uncertainty": 0.2,
                      "quote": "without deal", "reason": 'It says "without deal".'}]}
    fake = FakeLLM([ans], name="fake-model")
    first = score_evidence([item], st, calendar(), load_universe(), llm=fake, build_end=D).events[0]
    later = score_evidence([item], st, calendar(), load_universe(), llm=None, build_end=D + timedelta(days=200)).events[0]
    assert len(fake.calls) == 1 and later.model_dump() == first.model_dump() and later.classified_by == "llm"


def test_an_old_unscored_item_is_not_sent_and_its_flag_is_a_fixed_code(tmp_path):
    st = make_settings(tmp_path, llm_model="fake-model")
    fake = FakeLLM([], name="fake-model")
    run = score_evidence([news(MACRO, D, "Talks end", "n1")], st, calendar(), load_universe(), llm=fake, build_end=D + timedelta(days=200))
    e = run.events[0]
    assert fake.calls == [] and "llm_not_scored" in e.flags and run.llm.rejected[e.source_item_id] == "history_rules_only"


def test_psx_status_tags_added_after_posting_are_taken_out_of_the_title():
    html = ('<div><button data-total="1">x</button></div><table id="announcementsTable"><thead><tr><th>DATE</th><th>TIME</th><th>SYMBOL</th>'
            '<th>NAME</th><th>TITLE</th><th></th></tr></thead><tbody><tr><td>Nov 5, 2026</td><td>2:54 PM</td><td>OGDC</td><td>Oil</td>'
            '<td>General Meetings / Briefing Sessions <div class="tag tag--skim tag--def">REVOKED</div> </td>'
            '<td><a href="/download/document/288704.pdf">PDF</a></td></tr></tbody></table>')
    rows, _, _ = parse_announcements_page(html)
    assert rows[0].title == "General Meetings / Briefing Sessions" and rows[0].tags_at_fetch == ("REVOKED",)
    item = row_to_item(rows[0], None)
    assert "REVOKED" not in item.text and item.details["title"] == "General Meetings / Briefing Sessions"
    assert item.details["psx_tags_seen_at_fetch_not_at_posting"] == "REVOKED"


def test_real_scorer_disagreement_lowers_the_weight(tmp_path):
    st = make_settings(tmp_path, llm_model="fake-model")
    item = news("OGDC", D, "OGDC profit growth strong", "x", alias="OGDC")              # the lexicon says +1
    ans = {"items": [{"id": "i1", "event_type": "other", "direction": -1.0, "magnitude": 2, "relevance": 0.9, "uncertainty": 0.1,
                      "quote": "OGDC profit growth", "reason": 'It says "OGDC profit growth".'}]}
    e = score_evidence([item], st, calendar(), load_universe(), llm=FakeLLM([ans], name="fake-model"), build_end=D).events[0]
    assert e.disagreement == 1.0 and "scorers_disagree" in e.flags
    assert e.weight == pytest.approx(e.relevance * e.credibility * e.novelty * 0.5)


def test_the_daily_summary_is_a_citable_item_that_fits_a_bundle(tmp_path):
    _, store, _ = build_store(tmp_path)
    s = store.summary("HBL", date(2026, 10, 23))
    item = summary_to_item(s)
    assert item.id == "QSUM-PSX-HBL-20261023" and item.value == s.qual_score and item.details["top_card_ids"].startswith("QS-PSX-HBL-")
    EvidenceBundle(ticker="HBL", as_of=date(2026, 10, 23), items=(item,))
