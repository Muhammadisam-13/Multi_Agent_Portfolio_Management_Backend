"""Deterministic classifier, results-number scoring, payout scoring, lexicon, LM loader, combination, novelty, decay, timing."""

from datetime import date, time

import pandas as pd
import pytest

from app.data.qual.scoring import context as ctx
from app.data.qual.scoring.events import EVENT_TYPES, classify
from app.data.qual.scoring.lexicon import load_lm, score_lm, score_text
from app.data.qual.scoring.numbers import direction_from_change, score_payout, score_results
from app.data.qual.scoring.pipeline import apply_novelty, score_evidence
from app.data.tickers import load_universe
from app.schemas import MACRO

from tests.signals_helpers import ann, at, calendar, filing, make_settings, news

D = date(2026, 10, 22)


# --- classifier ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("title, event_type, rule", [
    ("Board Meeting", "board_meeting_notice", "board_meeting"),
    ("Intimation of Board Meeting & Notification of Closed Period", "board_meeting_notice", "board_meeting"),
    ("Disclosure of interest by a Director, CEO, or Executive of a listed company", "insider_dealing", "insider_dealing"),
    ("Forwarding detail of transactions under clause 5.6.1 (d) of PSX Regulations", "insider_dealing", "insider_dealing"),
    ("Credit of Interim Cash Dividend", "dividend_or_bonus", "dividend_or_bonus"),
    ("Right Shares Offer", "rights_issue", "rights_issue"),
    ("Financial Results for the Quarter Ended September 30, 2026", "results", "results"),
    ("Transmission of Quarterly Report for the period ended September 30, 2026", "other", "report_transmission"),
    ("Appointment of Chief Financial Officer", "management_or_auditor_change", "management_change"),
    ("Change of Member - Board of Management", "management_or_auditor_change", "management_change"),
    ("Scheme of Arrangement for Amalgamation", "merger_or_acquisition", "merger_or_acquisition"),
    ("Discovery of Hydrocarbons from Exploratory Well Baragzai X-01", "large_contract", "discovery"),
    ("Tal Block, imposition of windfall levy on oil / condensate", "legal_or_regulatory", "legal_or_regulatory"),
    ("Clarification of news item", "rumour_or_opinion", "news_clarification"),
    ("Notice of Annual General Meeting", "other", "general_meeting"),
])
def test_announcement_titles_map_to_a_fixed_type_and_the_rule_is_stored(title, event_type, rule):
    c = classify(ann("OGDC", D, title, "1"))
    assert (c.event_type, c.rule, c.classified_by) == (event_type, rule, "rules") and event_type in EVENT_TYPES


def test_unmatched_titles_stay_unclassified_and_category_is_only_a_fallback():
    assert classify(ann("OGDC", D, "Material Information", "1")).event_type is None
    c = classify(ann("OGDC", D, "Material Information", "1", category="Financial Results"))
    assert (c.event_type, c.rule) == ("results", "category:Financial Results")
    # the title wins over the tab
    assert classify(ann("OGDC", D, "Board Meeting", "1", category="Financial Results")).event_type == "board_meeting_notice"
    assert classify(ann("PPL", D, "Pak Petroleum Ltd", "1")).rule == "title_is_company_name"


def test_filings_are_results_and_news_has_its_own_rules():
    assert classify(filing("HBL", D, date(2026, 9, 30), "IIIQ", 36.84)).rule == "kind_filing"
    assert classify(news(MACRO, D, "SBP cuts policy rate by 100bps", "a")).event_type == "macro_or_policy"
    assert classify(news(MACRO, D, "Cement despatches rise 12pc", "b")).event_type == "sector_news"
    assert classify(news("OGDC", D, "OGDC chief visits Thar", "c", alias="OGDC")).event_type is None


# --- numbers --------------------------------------------------------------------------------------------------------------

def test_results_compare_the_quarter_alone_with_the_earlier_run_rate():
    hyr = filing("HBL", date(2026, 8, 4), date(2026, 6, 30), "HYR", 20.0)
    q3 = filing("HBL", date(2026, 10, 23), date(2026, 9, 30), "IIIQ", 33.0)        # Q3 alone 13.0 vs 10.0 a quarter: +30 %
    s = score_results(q3, [hyr])
    assert s.direction == 1.0 and s.magnitude == 3 and s.outcome == "beat"
    assert s.numbers["eps_quarter_alone"] == 13.0 and s.numbers["eps_prior_quarter_avg"] == 10.0 and s.numbers["eps_change_vs_run_rate"] == 0.3


def test_results_prefer_year_ago_and_abstain_without_a_comparison():
    ya = filing("OGDC", date(2025, 10, 30), date(2025, 9, 30), "IQ", 10.0)
    now = filing("OGDC", date(2026, 10, 30), date(2026, 9, 30), "IQ", 9.5)            # -5 %: mildly negative
    s = score_results(now, [ya])
    assert (s.direction, s.magnitude, s.outcome) == (-0.5, 1, "miss") and "year earlier" in s.detail
    alone = score_results(now, [])
    assert alone.direction is None and alone.magnitude is None and "no_comparison" in alone.flags


def test_results_new_fiscal_year_uses_previous_full_year_and_ignore_other_basis_and_later_filings():
    yr = filing("LUCK", date(2026, 8, 10), date(2026, 6, 30), "YR", 40.0)
    iq = filing("LUCK", date(2026, 10, 29), date(2026, 9, 30), "IQ", 10.2)            # vs 40 / 4 = 10: +2 %, in line
    assert score_results(iq, [yr]).outcome == "inline"
    cons = filing("LUCK", date(2026, 8, 10), date(2026, 6, 30), "YR", 80.0, basis="consolidated")
    assert score_results(iq, [cons]).direction is None                                  # consolidated is not compared with standalone
    later = filing("LUCK", date(2026, 11, 1), date(2026, 6, 30), "YR", 1.0)
    assert score_results(iq, [later]).direction is None                                 # a later filing is never used


def test_results_comparison_is_skipped_across_a_corporate_action():
    hyr = filing("SYS", date(2026, 8, 27), date(2026, 6, 30), "HYR", 2.0)
    q3 = filing("SYS", date(2026, 10, 26), date(2026, 9, 30), "IIIQ", 3.5)
    s = score_results(q3, [hyr], breaks=[date(2026, 9, 15)])
    assert s.direction is None and "comparison_skipped_corporate_action" in s.flags


def test_payout_yield_from_the_last_close_before_and_change_against_the_same_stage():
    closes = pd.Series([200.0, 250.0, 999.0], index=[date(2026, 10, 20), date(2026, 10, 21), date(2026, 10, 22)])
    prev = filing("MCB", date(2026, 8, 6), date(2026, 6, 30), "HYR", 22.0, cash_pct=90, stage="interim ii")
    now = filing("MCB", D, date(2026, 9, 30), "IIIQ", 35.0, cash_pct=100, stage="interim iii")
    s = score_payout(now, [prev], closes)
    assert s.numbers["price_before"] == 250.0                                            # the close of the announcement day is not used
    assert s.numbers["dps_rs_assumed"] == 10.0 and s.numbers["dividend_yield_pct"] == 4.0 and s.magnitude == 3
    assert s.outcome == "raised" and s.direction == 1.0 and "face_value_assumed_rs10" in s.flags
    first = score_payout(now, [], closes)
    assert first.direction is None and first.magnitude == 3


def test_direction_thresholds():
    assert [direction_from_change(c) for c in (0.2, 0.05, 0.0, -0.05, -0.2)] == [1.0, 0.5, 0.0, -0.5, -1.0]


# --- lexicon ----------------------------------------------------------------------------------------------------------------

def test_lexicon_scores_words_phrases_and_negation_and_abstains_without_words():
    assert score_text("Profit jumps on strong growth").direction == 1.0
    assert score_text("Shares plunge after loss").direction == -1.0
    assert score_text("Profit not strong").direction == 0.0              # one positive, one flipped to negative
    assert score_text("Interim dividend announced").positive == ("interim dividend",)
    s = score_text("Board meeting and closed period")                      # PSX procedural phrases are neutral
    assert s.direction is None and s.magnitude is None
    h = score_text("Company may consider expansion, reportedly")
    assert h.uncertainty == pytest.approx(0.9) and "reportedly" in h.hedges
    assert score_text("Lower circuit hit as court petition filed").litigation == ("court", "petition")


def test_lm_loader_reads_the_users_csv_and_ignores_removed_words(tmp_path):
    f = tmp_path / "lm.csv"
    f.write_text("Word,Negative,Positive,Uncertainty,Litigious\nGAIN,0,2009,0,0\nLOSS,2009,0,0,0\nOLDWORD,0,-2012,0,0\nMAYBE,0,0,2009,0\n",
                 encoding="utf-8")
    lm = load_lm(str(f))
    assert "gain" in lm.positive and "oldword" not in lm.positive and "maybe" in lm.uncertainty
    assert score_lm("gain gain loss", lm).direction == pytest.approx(1 / 3, abs=1e-4)


# --- combination, disagreement, novelty, decay, timing -----------------------------------------------------------------------

def test_combine_ignores_abstentions_and_measures_disagreement():
    d, m, dis, flags = ctx.combine([("rules", 1.0, 3), ("lexicon", None, None)], "results")
    assert (d, m, dis, flags) == (1.0, 3, 0.0, [])
    d, m, dis, flags = ctx.combine([("rules", 1.0, 2), ("lexicon", -1.0, 1)], "results")
    assert d == pytest.approx((1.0 - 0.5) / 1.5, abs=1e-4) and m == 2 and dis == 1.0 and "scorers_disagree" in flags
    assert ctx.combine([], "merger_or_acquisition")[:2] == (0.0, 3)


def test_disagreement_lowers_the_weight():
    st = make_settings()
    run = score_evidence([news("OGDC", D, "OGDC profit up but loss widens at unit", "x", alias="OGDC")], st, calendar(), load_universe())
    e = run.events[0]
    agree = e.model_copy(update={"disagreement": 0.0})
    assert e.weight == pytest.approx(agree.weight) if e.disagreement == 0 else e.weight < agree.weight
    assert e.model_copy(update={"disagreement": 1.0}).weight == pytest.approx(agree.weight * 0.5)


def test_novelty_repeated_news_counts_once_and_results_group_is_one_event():
    st, cal, u = make_settings(), calendar(), load_universe()
    items = [news(MACRO, D, "SBP keeps policy rate unchanged at 11 percent", "a"),
             news(MACRO, date(2026, 10, 23), "SBP keeps policy rate unchanged at 11 percent today", "b"),
             filing("HBL", D, date(2026, 9, 30), "IIIQ", 36.8), filing("HBL", D, date(2026, 9, 30), "IIIQ", 35.2, basis="consolidated"),
             ann("HBL", D, "Financial Results for the Nine Months Ended September 30, 2026", "9", hh=16),
             ann("OGDC", D, "Material Information", "1"), ann("OGDC", date(2026, 10, 23), "Material Information", "2")]
    ev = {e.source_item_id: e for e in score_evidence(items, st, cal, u).events}
    assert ev["MACRO-NEWS-a"].novelty == 1.0 and ev["MACRO-NEWS-b"].novelty == 0.0 and ev["MACRO-NEWS-b"].linked_to == "MACRO-NEWS-a|macro_or_policy"
    primary = [e for e in ev.values() if e.ticker == "HBL" and e.novelty == 1.0]
    assert len(primary) == 1 and "UNCONSOLIDATED" in primary[0].source_item_id
    assert ev["HBL-ANN-9"].novelty == 0.0 and "same_results_event" in ev["HBL-ANN-9"].flags
    assert ev["OGDC-ANN-1"].novelty == ev["OGDC-ANN-2"].novelty == 1.0      # separate PSX notices with a generic title


def test_decay_half_life_and_effective_day_rule():
    assert ctx.decay(0, 10) == 1.0 and ctx.decay(10, 10) == pytest.approx(0.5) and ctx.decay(20, 10) == pytest.approx(0.25)
    cal, cut = calendar(), time(13, 0)
    assert ctx.effective_day(ann("OGDC", D, "x", "1", hh=10), cal, cut) == D                       # before the cutoff: that close
    assert ctx.effective_day(ann("OGDC", D, "x", "1", hh=15), cal, cut) == date(2026, 10, 23)      # after it: the next close
    no_time = ann("OGDC", D, "x", "1").model_copy(update={"published_at": None})
    assert ctx.effective_day(no_time, cal, cut) == date(2026, 10, 23)                              # unknown time: next close
    sat = ann("OGDC", date(2026, 10, 24), "x", "1").model_copy(update={"published_at": at(date(2026, 10, 24), 9)})
    assert ctx.effective_day(sat, cal, cut) == date(2026, 10, 26)                                  # closed day: next trading day


def test_relevance_and_credibility_tables():
    st = make_settings()
    assert ctx.credibility(ann("OGDC", D, "x", "1"), st.qual_credibility) == 0.9
    assert ctx.relevance(ann("OGDC", D, "x", "1"), 0.2) == 1.0
    assert ctx.relevance(news("OGDC", D, "OGDC gains", "n", alias="OGDC"), None) == 0.9
    assert ctx.relevance(news("OGDC", D, "Oil and Gas Development gains", "n", alias="Oil and Gas Development"), 0.4) == 0.6
    assert ctx.relevance(news(MACRO, D, "Market", "m"), None) == 0.5


def test_apply_novelty_keeps_order_and_unrelated_events():
    st = make_settings()
    run = score_evidence([ann("OGDC", D, "Board Meeting", "1")], st, calendar(), load_universe())
    assert [e.key for e in apply_novelty(run.events)] == [e.key for e in run.events]
