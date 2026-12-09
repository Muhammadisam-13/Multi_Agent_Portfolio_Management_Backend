"""Advisor build plan B1: the scoring and debate universes, can_debate, evidence_depth, as_of slicing, ticker isolation and the lot-size status.
Synthetic prices and items only; no network, no model."""

from datetime import date, timedelta

import pandas as pd
import pytest

from app.advisor.data import AdvisorData, can_debate, debate_universe, evidence_depth, item_depth, lot_size, scoring_universe
from app.bridge.mizan import load_mizan_store, to_trader_item
from app.data.tickers import load_universe
from app.portfolio.market import MarketData
from app.schemas import MACRO, EvidenceItem
from tests.mizan_bridge_helpers import AS_OF as BRIDGE_AS_OF, FUTURE_ANN, bsettings, write_mizan_snapshot
from tests.portfolio_helpers import frame, psettings

from mizan.schemas import EvidenceItem as MizanItem      # importable: the bridge helpers put the repo root on the path

END = date(2026, 12, 8)


def days_frame(n: int, seed: int = 1) -> pd.DataFrame:
    return frame(seed, n=n, end=END)


def mizan(id_, ticker, type_, day, text):
    return to_trader_item(MizanItem(id_, ticker, "psx", type_, day, text))


@pytest.fixture
def s(tmp_path):
    return psettings(tmp_path)


# --- universes -----------------------------------------------------------------------------------------------------------------------------
def test_scoring_universe_needs_250_trading_days_up_to_as_of(s):
    frames = {"OGDC": days_frame(300), "PPL": days_frame(250, 2), "NEWCO": days_frame(120, 3)}
    scoring, cov, excluded = scoring_universe(frames, END, 250)
    assert scoring == ("OGDC", "PPL") and cov["PPL"].days == 250 and cov["OGDC"].last == END
    assert "NEWCO" in excluded and "120 trading days" in excluded["NEWCO"] and "at least 250" in excluded["NEWCO"]


def test_an_earlier_as_of_counts_only_the_days_before_it(s):
    frames = {"OGDC": days_frame(300)}
    early = frames["OGDC"]["date"].iloc[99]                    # 100 rows dated on or before it
    scoring, cov, excluded = scoring_universe(frames, early, 250)
    assert scoring == () and cov["OGDC"].days == 100 and cov["OGDC"].last == early and "OGDC" in excluded


def test_min_days_is_a_setting(tmp_path):
    s = psettings(tmp_path, scoring_min_days=100)
    data = AdvisorData(MarketData({"NEWCO": days_frame(120)}, "synthetic", s), [], s)
    assert data.universes(END).scoring == ("NEWCO",)


def test_debate_universe_is_universe_json_and_can_debate_follows_it():
    u = load_universe()
    assert debate_universe() == tuple(sorted(u.tickers())) and len(debate_universe()) == 25
    assert can_debate("OGDC") and can_debate(" ogdc ")
    assert not can_debate("ZZZNOTLISTED")


def test_scored_but_not_debatable_stocks_are_listed_apart(s):
    m = MarketData({"OGDC": days_frame(300), "ZZZKSE": days_frame(300, 4)}, "synthetic", s)
    u = AdvisorData(m, [], s).universes(END)
    assert u.scoring == ("OGDC", "ZZZKSE") and u.scoring_not_debatable == ("ZZZKSE",)
    assert "OGDC" in u.debate and "ZZZKSE" not in u.debate and "OGDC" not in u.debate_not_scored
    assert u.price_source == "synthetic" and u.as_of == END and u.min_days == 250


def test_scoring_candidates_can_be_limited_to_a_list(s):
    m = MarketData({"OGDC": days_frame(300), "ENGRO": days_frame(300, 5)}, "synthetic", s)
    u = AdvisorData(m, [], s, candidates=["OGDC", "PPL"]).universes(END)
    assert u.scoring == ("OGDC",) and "ENGRO" not in u.coverage
    assert u.coverage["PPL"].days == 0 and "0 trading days" in u.excluded["PPL"]


# --- no look-ahead in the price access ------------------------------------------------------------------------------------------------------
def test_prices_never_hold_a_row_after_as_of(s):
    m = MarketData({"OGDC": days_frame(300)}, "synthetic", s)
    data = AdvisorData(m, [], s)
    as_of = END - timedelta(days=30)
    f = data.prices("OGDC", as_of)
    assert f["date"].max() <= as_of and len(f) < 300
    f.loc[0, "close"] = -1.0                                         # a copy: the market is not changed
    assert (m.frames["OGDC"]["close"] > 0).all()
    assert data.prices("OGDC", date(2000, 1, 1)) is None and data.prices("NOPE", END) is None


def test_universes_and_facts_use_only_rows_up_to_as_of(s):
    m = MarketData({"OGDC": days_frame(300)}, "synthetic", s)
    data = AdvisorData(m, [], s)
    as_of = m.frames["OGDC"]["date"].iloc[259]
    u = data.universes(as_of)
    assert u.coverage["OGDC"].days == 260 and u.coverage["OGDC"].last == as_of
    facts = data.facts("OGDC", as_of)
    assert facts["price_days"] == 260 and facts["last_price"] == as_of.isoformat() and facts["as_of"] == as_of.isoformat()


# --- evidence depth --------------------------------------------------------------------------------------------------------------------------
def test_item_depth_rules_for_mizan_items():
    d = date(2026, 11, 1)
    assert item_depth(mizan("A-1", "OGDC", "announcement", d, "OGDC announcement on 2026-11-01 at 10:00: X. Document text: profit rose.")) == "full_text"
    assert item_depth(mizan("A-2", "OGDC", "announcement", d,
                            "OGDC announcement on 2026-11-01 at 10:00: X. The attached document is 40 pages long; its opening reads: Dear members")) == "full_text"
    assert item_depth(mizan("A-3", "OGDC", "announcement", d,
                            "OGDC announcement on 2026-11-01 at 10:00: Board meeting. The attached PDF has no text layer, so its content is not available (needs OCR).")) == "title"
    assert item_depth(mizan("R-1", "OGDC", "financial_results", d, "OGDC results: EPS 4.0 PKR.")) == "title"
    assert item_depth(mizan("N-1", "OGDC", "corporate_notice", d, "OGDC AGM on 2026-11-20.")) == "title"
    assert item_depth(mizan("P-1", "OGDC", "report_section", d, "Directors' report: production rose.")) == "full_text"
    assert item_depth(mizan("S-1", "OGDC", "presentation_section", d, "Slide 4: reserves.")) == "full_text"
    assert item_depth(mizan("OGDC-2026-11-01", "OGDC", "price", d, "OGDC on 2026-11-01: open 1.00, high 2.00, low 0.50, close 1.50 PKR")) is None
    assert item_depth(mizan("MACRO-POLICY-1", MACRO, "policy_rate", d, "SBP kept the rate.")) is None


def test_item_depth_rules_for_our_own_items():
    d = date(2026, 11, 1)
    report = EvidenceItem(id="OGDC-REPORT-9-p003-0", ticker="OGDC", source="psx", kind="filing", date=d, text="page 3: text",
                          details={"section": "report"})
    none = EvidenceItem(id="OGDC-REPORT-9-none", ticker="OGDC", source="psx", kind="filing", date=d, text="no passages",
                        details={"section": "report"})
    news = EvidenceItem(id="OGDC-NEWS-ab12", ticker="OGDC", source="dawn", kind="news", date=d, text="OGDC finds gas")
    ind = EvidenceItem(id="OGDC-IND-2026-11-01", ticker="OGDC", source="computed", kind="indicator", date=d, text="RSI 50", value=50.0)
    assert [item_depth(i) for i in (report, none, news, ind)] == ["full_text", "title", "title", None]


def test_depth_levels_and_no_look_ahead():
    items = [mizan("OGDC-R", "OGDC", "financial_results", date(2026, 10, 1), "OGDC results: EPS 4.0 PKR."),
             mizan("OGDC-A", "OGDC", "announcement", date(2026, 11, 1), "OGDC announcement: X. Document text: profit rose.")]
    assert evidence_depth(items, "OGDC", date(2026, 9, 30)).depth == "prices_only"
    early = evidence_depth(items, "OGDC", date(2026, 10, 31))
    assert early.depth == "titles_only" and early.n_full_text == 0 and early.n_titles == 1 and early.newest_text_date == date(2026, 10, 1)
    late = evidence_depth(items, "ogdc", date(2026, 11, 1), "demo")
    assert late.depth == "full_text" and late.n_full_text == 1 and late.ticker == "OGDC" and late.snapshot == "demo"


def test_depth_is_isolated_per_ticker_and_ignores_macro():
    d = date(2026, 11, 1)
    items = [mizan("HBL-A", "HBL", "announcement", d, "HBL announcement: X. Document text: deposits rose."),
             mizan("MACRO-CPI-1", MACRO, "inflation", d, "CPI 4.2%."),
             mizan("OGDC-2026-11-01", "OGDC", "price", d, "OGDC on 2026-11-01: open 1.00, high 2.00, low 0.50, close 1.50 PKR")]
    assert evidence_depth(items, "OGDC", d).depth == "prices_only"
    assert evidence_depth(items, "HBL", d).depth == "full_text"
    assert evidence_depth(items, MACRO, d).depth == "prices_only"


def test_advisor_data_from_a_mizan_store(tmp_path):
    folder = write_mizan_snapshot(tmp_path / "snaps")
    s = bsettings(tmp_path, folder.parent, scoring_min_days=250)
    store = load_mizan_store(s)
    m = MarketData({t: frame(i + 1, n=300, end=BRIDGE_AS_OF) for i, t in enumerate(("OGDC", "HBL", "ZZZOTHER"))}, "synthetic", s)
    data = AdvisorData.from_store(m, store, s)
    assert data.candidates == ("HBL", "OGDC")                       # the snapshot's tickers; MACRO and the price-only extra are left out
    assert data.evidence_depth("OGDC", BRIDGE_AS_OF).depth == "full_text"     # report passage
    assert data.evidence_depth("HBL", BRIDGE_AS_OF).depth == "titles_only"    # a board-meeting title only
    ogdc = data.evidence_depth("OGDC", BRIDGE_AS_OF)
    assert ogdc.newest_text_date <= BRIDGE_AS_OF and store.get(FUTURE_ANN) is not None   # the future item exists but is not counted
    assert data.evidence_depth("OGDC", date(2026, 9, 24)).depth == "prices_only"
    assert data.universes(BRIDGE_AS_OF).scoring == ("HBL", "OGDC")


# --- lot size ----------------------------------------------------------------------------------------------------------------------------------
def test_lot_size_is_marked_assumed_in_every_output(s):
    lot = lot_size("ogdc", s)
    assert (lot.ticker, lot.shares, lot.status) == ("OGDC", 1, "assumed") and "TO CONFIRM" in lot.note
    m = MarketData({"OGDC": days_frame(300)}, "synthetic", s)
    facts = AdvisorData(m, [], s).facts("OGDC", END)
    assert facts["lot_size"] == 1 and facts["lot_size_status"] == "assumed" and "TO CONFIRM" in facts["lot_size_note"]
    assert facts["price_source"] == "synthetic" and facts["can_debate"] is True and facts["scored"] is True
    assert facts["evidence_depth"] == "prices_only"
