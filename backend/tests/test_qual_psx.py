"""PSX announcements and the financial results table, parsed from hand-written fixtures (tests/fixtures/qual, README there).

The parsers are adapted from the teammate's announcements.py and results_table.py: cases of their tests (columns changed,
unreadable rows, repeated postings, dates, loss in parentheses) are kept, with ours added for category, details and as-of."""

from datetime import date, datetime

import pytest

from app.data.fetch.errors import BlockedError, StructureChangedError
from app.data.qual.psx_announcements import (
    PsxAnnouncements, classify_title, parse_announcements_page, parse_company_tabs, published_at, row_to_item,
)
from app.data.qual.psx_results import (
    PsxResults, ex_date_from_closure, name_map, parse_closure, parse_number, parse_payout, parse_results_page, drop_repeated_postings,
)
from app.data.tickers import load_universe
from app.schemas import PKT, EvidenceBundle
from tests.qual_helpers import END, NOW, START, FakeQualClient, calendar, read
from tests.quant_helpers import settings


# --- announcements list ---------------------------------------------------------

def test_the_announcements_fragment_is_parsed_into_dated_rows():
    rows, total, problems = parse_announcements_page(read("announcements_OGDC.html"))
    assert total == 6 and problems == []
    assert [r.day for r in rows][:2] == [date(2026, 11, 10), date(2026, 11, 10)]
    assert rows[0].symbol == "OGDC" and rows[0].title == "Material Information" and rows[0].doc_id == "900101"
    assert rows[4].doc_id is None and rows[4].title == "Intimation of Corporate Briefing Session"


def test_a_changed_table_is_reported_not_silently_misread():
    html = read("announcements_OGDC.html").replace("<th>TITLE</th>", "<th>SUBJECT</th>")
    with pytest.raises(StructureChangedError):
        parse_announcements_page(html)
    with pytest.raises(StructureChangedError):
        parse_announcements_page("<div>nothing here</div>")


def test_unreadable_rows_are_skipped_with_a_note_unless_too_many():
    html = read("announcements_HBL.html").replace("Nov 9, 2026", "someday")
    with pytest.raises(StructureChangedError):                     # one of two rows is 50 %, above the 5 % limit
        parse_announcements_page(html)
    rows, _, problems = parse_announcements_page(html, max_skipped_fraction=0.6)
    assert len(rows) == 1 and "skipped announcement row" in problems[0]


def test_company_page_tabs_give_the_category_PSX_shows():
    cats = parse_company_tabs(read("company_OGDC.html"))
    assert cats == {"900104": "Financial Results", "900103": "Board Meetings", "900101": "Others", "900102": "Others"}
    with pytest.raises(StructureChangedError):
        parse_company_tabs("<html></html>")


@pytest.mark.parametrize("title,cls", [
    ("Board Meeting to be held on November 19, 2026", "board_meeting"),
    ("Financial Results for the Quarter Ended September 30, 2026", "financial_results"),
    ("Transmission of Annual Report for the Year Ended June 30, 2026", "financial_results"),
    ("Credit of Cash Dividend", "dividend_or_bonus"),
    ("Notice of Extraordinary General Meeting", "agm_egm"),
    ("Material Information", "material_information"),
    ("Intimation of Corporate Briefing Session", "other")])
def test_title_classes_are_plain_keyword_rules(title, cls):
    assert classify_title(title) == cls


def test_an_announcement_row_becomes_an_item_with_date_time_category_and_pdf_link():
    rows, _, _ = parse_announcements_page(read("announcements_OGDC.html"))
    item = row_to_item(rows[2], "Board Meetings")
    assert item.kind == "announcement" and item.ticker == "OGDC" and item.market == "PSX"
    assert item.id == "OGDC-ANN-900103" and item.source == "psx_announcements"
    assert item.date == date(2026, 11, 5)
    assert item.published_at == datetime(2026, 11, 5, 11, 2, tzinfo=PKT)
    assert item.category == "Board Meetings" and item.details["title_class"] == "board_meeting"
    assert item.source_url == "https://dps.psx.com.pk/download/document/900103.pdf"
    assert "PSX lists it under: Board Meetings" in item.text and "2026-11-05" in item.text
    nodoc = row_to_item(rows[4], None)
    assert nodoc.category is None and nodoc.source_url == "https://dps.psx.com.pk/company/OGDC" and nodoc.id.startswith("OGDC-ANN-20261022-")


def test_time_of_day_is_kept_in_pakistan_time_and_an_unreadable_time_is_none():
    assert published_at(date(2026, 11, 5), "9:16 AM") == datetime(2026, 11, 5, 9, 16, tzinfo=PKT)
    assert published_at(date(2026, 11, 5), "12:02 PM") == datetime(2026, 11, 5, 12, 2, tzinfo=PKT)
    assert published_at(date(2026, 11, 5), "soon") is None


def test_the_fetcher_lists_reads_categories_drops_rows_outside_the_window_and_stays_cache_first(tmp_path):
    client = FakeQualClient()
    a = PsxAnnouncements(settings(tmp_path), client, tmp_path / "qual", live=True, now=NOW)
    res = a.collect(["OGDC", "HBL"], START, END)
    ogdc = [i for i in res.items if i.ticker == "OGDC"]
    assert len(ogdc) == 5 and len(res.items) == 7                     # the Sep 29 row is outside the window
    assert any("outside the requested window" in w for w in res.warnings)
    cats = {i.id: i.category for i in ogdc}
    assert cats["OGDC-ANN-900104"] == "Financial Results" and cats["OGDC-ANN-900101"] == "Others"
    assert [i.category for i in res.items if i.ticker == "HBL"] == [None, None]       # HBL's company page is not served: no category
    assert any("no categories" in w for w in res.warnings)
    posts = sum(m == "POST" for m, _, _ in client.calls)
    again = PsxAnnouncements(settings(tmp_path), client, tmp_path / "qual", live=True, now=NOW).collect(["OGDC", "HBL"], START, END)
    assert sum(m == "POST" for m, _, _ in client.calls) == posts and len(again.items) == 7     # fresh cached lists: no new list request
    assert client.calls_to("/company/OGDC") == 1                                                # OGDC's page cached; HBL's failed, so it is asked again


def test_cache_only_reads_the_cache_and_reports_what_is_missing(tmp_path):
    client = FakeQualClient(live=False)
    res = PsxAnnouncements(settings(tmp_path), client, tmp_path / "qual", live=False, now=NOW).collect(["OGDC"], START, END)
    assert res.items == [] and "nothing cached" in res.missing[0] and client.calls == []


def test_a_failing_ticker_does_not_stop_the_others(tmp_path):
    res = PsxAnnouncements(settings(tmp_path), FakeQualClient(), tmp_path / "qual", live=True, now=NOW).collect(["ZZZZ", "HBL"], START, END)
    assert "ZZZZ" in res.failed and len([i for i in res.items if i.ticker == "HBL"]) == 2 and res.blocked is None


def test_a_refusal_keeps_what_was_collected_and_asks_for_nothing_more(tmp_path):
    client = FakeQualClient(symbol_errors={"OGDC": BlockedError("HTTP 403")})
    res = PsxAnnouncements(settings(tmp_path), client, tmp_path / "qual", live=True, now=NOW).collect(["HBL", "OGDC", "ZZZZ"], START, END)
    assert "PSX refused /announcements twice" in res.blocked and len([i for i in res.items if i.ticker == "HBL"]) == 2
    assert [s for m, _, s in client.calls if m == "POST"] == ["HBL", "OGDC", "OGDC"]   # the session retries once with a fresh token (D7); ZZZZ is never asked


# --- financial results table ----------------------------------------------------

def test_results_rows_carry_the_date_of_their_header_and_a_changed_page_is_reported():
    rows, problems = parse_results_page(read("results_page.html"))
    assert problems == [] and len(rows) == 8
    assert rows[0].day == date(2026, 10, 30) and rows[-1].day == date(2026, 6, 2)
    with pytest.raises(StructureChangedError):
        parse_results_page(read("results_page.html").replace("<td>EPS /(LPS) </td>", "<td>Earnings</td>"))
    with pytest.raises(StructureChangedError):
        parse_results_page("<html><table><tr><td>Other</td></tr></table></html>")


def test_a_posting_repeated_within_seconds_is_dropped_and_the_earliest_kept():
    rows, _ = parse_results_page(read("results_page.html"))
    kept, dropped = drop_repeated_postings(rows)
    assert len(dropped) == 1 and dropped[0].time == "15:20:12"
    assert sum(r.company.startswith("Oil") and r.day == date(2026, 10, 30) for r in kept) == 2      # UCS and CS stay


@pytest.mark.parametrize("cell,value", [("259,134.869 (UCS)", 259134.869), ("(15.200) (UCS)", -15.2), ("(0.45)", -0.45), ("26.8", 26.8), ("-", None), ("n/a", None)])
def test_numbers_losses_in_parentheses_and_dashes(cell, value):
    assert parse_number(cell) == value


def test_payout_text_is_split_by_kind_with_an_assumed_legend():
    assert parse_payout("60% (F) (D)") == {"dividend_cash_pct": 60.0, "payout_stage": "final"}
    assert parse_payout("32.50%(iii) (D)") == {"dividend_cash_pct": 32.5, "payout_stage": "interim iii"}
    assert parse_payout("10%(B)") == {"bonus_pct": 10.0}
    assert parse_payout("15% (R) 20% (D)") == {"right_pct": 15.0, "dividend_cash_pct": 20.0}
    assert parse_payout("-") == {}


def test_book_closure_and_the_derived_ex_date():
    assert parse_closure("12/11/2026 - 13/11/2026") == (date(2026, 11, 12), date(2026, 11, 13))
    assert parse_closure("13/11/2026 - 12/11/2026") is None and parse_closure("-") is None
    cal = calendar()
    assert ex_date_from_closure(date(2026, 11, 12), cal) == date(2026, 11, 11)
    assert ex_date_from_closure(date(2026, 11, 16), cal) == date(2026, 11, 13)          # Monday: the Friday before
    assert ex_date_from_closure(date(2026, 12, 14), cal) == date(2026, 12, 11)          # past the calendar: the weekday rule


def run_results(tmp_path, tickers=("OGDC", "HBL", "PPL", "SYS"), start=START, end=END):
    return PsxResults(settings(tmp_path), FakeQualClient(), tmp_path / "qual", True, load_universe(), calendar(), now=NOW).collect(list(tickers), start, end)


def test_results_become_filings_with_numbers_in_text_and_value_fields(tmp_path):
    res = run_results(tmp_path)
    by_id = {i.id: i for i in res.items}
    ucs = by_id["OGDC-RESULT-2026-10-30-20260930IQ-UNCONSOLIDATED-152010"]
    assert ucs.kind == "filing" and ucs.source == "psx_results" and ucs.date == date(2026, 10, 30)
    assert ucs.value == 26.8 and ucs.values == {"profit_before_tax_mn": 175804.311, "profit_after_tax_mn": 115263.205, "eps": 26.8, "dividend_cash_pct": 32.5}
    assert "earnings per share Rs 26.80" in ucs.text and "first quarter ended 30 September 2026" in ucs.text and "32.50%(i) (D)" in ucs.text
    assert ucs.published_at == datetime(2026, 10, 30, 15, 20, 10, tzinfo=PKT)
    d = ucs.details
    assert d["book_closure_start"] == "2026-11-12" and d["book_closure_end"] == "2026-11-13" and d["payout_stage"] == "interim i"
    assert d["ex_dividend_date"] == "2026-11-11" and "derived" in d["ex_dividend_date_basis"] and "not shown by PSX" in ucs.text
    cs = by_id["OGDC-RESULT-2026-10-30-20260930IQ-CONSOLIDATED-152011"]
    assert cs.value == 27.45 and "ex_dividend_date" not in cs.details and "dividend_cash_pct" not in (cs.values or {})
    assert len([i for i in res.items if i.kind == "filing" and i.ticker == "OGDC"]) == 2           # both bases kept, the repeat dropped


def test_a_loss_a_bonus_and_a_notice_without_figures(tmp_path):
    res = run_results(tmp_path)
    hbl = next(i for i in res.items if i.ticker == "HBL")
    assert hbl.value == -0.45 and "(loss per share) of Rs 0.45" in hbl.text and "(loss) of Rs 12.398 million" in hbl.text
    ppl = next(i for i in res.items if i.ticker == "PPL")
    assert ppl.values["bonus_pct"] == 10.0 and ppl.details["ex_dividend_date"] == "2026-10-22"
    sys_ = next(i for i in res.items if i.ticker == "SYS")
    assert sys_.kind == "announcement" and sys_.details["agm_date"] == "2026-10-31" and sys_.details["agm_kind"] == "EOGM" and sys_.value is None


def test_unknown_companies_are_counted_not_guessed_and_the_window_is_respected(tmp_path):
    res = run_results(tmp_path)
    assert res.unmatched == {"Unlisted Sugar Mills Limited": 1}
    assert all(i.ticker in {"OGDC", "HBL", "PPL", "SYS"} for i in res.items)
    assert not any(i.date == date(2026, 6, 2) for i in res.items)                                   # before START
    only_ogdc = run_results(tmp_path / "o", tickers=("OGDC",))
    assert {i.ticker for i in only_ogdc.items} == {"OGDC"}


def test_company_names_map_exactly_and_a_name_shared_by_two_tickers_is_refused():
    names = name_map(load_universe())
    assert names[("oil", "and", "gas", "development")] == "OGDC"
    assert ("systems", "limited") in names                      # a two-word name keeps "limited" (see aliases._phrase)
    import json
    bad = {"stocks": [{"ticker": "AAA", "names": ["Same Name Limited"], "sector": "x"}, {"ticker": "BBB", "names": ["Same Name Ltd"], "sector": "y"}],
           "indices": [{"code": "K", "name": "k", "role": "benchmark"}]}
    import tempfile, pathlib
    p = pathlib.Path(tempfile.mkdtemp()) / "u.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError):
        name_map(load_universe(p))


def test_results_cache_only_and_items_are_valid_for_a_bundle(tmp_path):
    cache_only = PsxResults(settings(tmp_path / "c"), FakeQualClient(live=False), tmp_path / "c" / "qual", False, load_universe(), now=NOW)
    assert "nothing cached" in cache_only.collect(["OGDC"], START, END).missing[0]
    items = [i for i in run_results(tmp_path).items if i.ticker == "OGDC"]
    EvidenceBundle(ticker="OGDC", as_of=date(2026, 10, 30), items=tuple(items))              # dated on the as_of day: allowed
    with pytest.raises(ValueError, match="look-ahead"):
        EvidenceBundle(ticker="OGDC", as_of=date(2026, 10, 29), items=tuple(items))


def test_the_results_page_is_asked_with_the_long_timeout_and_other_requests_keep_the_default(tmp_path):
    from app.data.fetch.client import PoliteClient

    seen = []

    class Session:
        def get(self, url, headers=None, timeout=None, params=None):
            seen.append((url, timeout))

            class R:
                status_code, text, content = 200, read("results_page.html"), b""
            return R()

    st = settings(tmp_path, fetch_timeout_s=30.0)
    client = PoliteClient(st, session=Session(), sleep=lambda s: None, clock=lambda: 0.0, live=True)
    PsxResults(st, client, tmp_path / "qual", True, load_universe(), now=NOW).collect(["OGDC"], START, END)
    client.get_text("https://example.invalid/other")
    assert seen == [("https://www.psx.com.pk/psx/announcement/financial-announcements", 90), ("https://example.invalid/other", 30.0)]
