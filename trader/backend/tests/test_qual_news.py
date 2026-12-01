"""RSS parsing, alias matching and de-duplication, on the hand-written feed (tests/fixtures/qual/dawn_feed.xml)."""

from datetime import date, datetime

import pytest

from app.data.fetch.errors import StructureChangedError
from app.data.qual.aliases import AliasMatcher, normalise
from app.data.qual.dedupe import dedupe, jaccard, title_tokens
from app.data.qual.news_rss import Feed, NewsCollector, parse_rss, snippet
from app.data.qual.registry import SOURCES
from app.data.tickers import load_universe
from app.schemas import MACRO, PKT, EvidenceItem
from tests.qual_helpers import END, FEED_URL, NOW, START, FakeQualClient, read
from tests.quant_helpers import settings

MATCHER = AliasMatcher(load_universe())


# --- RSS parsing ------------------------------------------------------------------

def test_the_feed_is_parsed_with_html_stripped_and_timezones_kept():
    entries = parse_rss(read("dawn_feed.xml"))
    assert len(entries) == 8
    first = entries[0]
    assert first.title.startswith("Oil and Gas Development Company announces") and first.link == "https://example.invalid/story/1001"
    assert "<p>" not in first.description and first.description.startswith("The company said on Thursday")
    assert first.published == datetime(2026, 11, 12, 8, 52, 32, tzinfo=PKT)
    assert entries[5].published is None                                    # no pubDate


def test_a_feed_with_a_doctype_or_entities_or_broken_xml_is_refused_unparsed():
    for bad in ('<!DOCTYPE rss [<!ENTITY x "y">]><rss version="2.0"><channel></channel></rss>', "<rss><channel>", "not xml at all",
                '<feed xmlns="http://www.w3.org/2005/Atom"></feed>'):
        with pytest.raises(StructureChangedError):
            parse_rss(bad)


def test_snippets_never_exceed_the_limit_and_cut_at_a_word():
    long = "word " * 100
    s = snippet(long, 200)
    assert len(s) <= 200 and s.endswith("…") and not s[:-1].endswith(" ")
    assert snippet("short", 200) == "short" and snippet("anything", 0) == "" and snippet("", 200) == ""


# --- alias matching ---------------------------------------------------------------

def tick(text):
    return [(m.ticker, m.alias) for m in MATCHER.match(text)]


def test_a_company_name_matches_whatever_the_ampersand_or_limited():
    assert [t for t, _ in tick("Oil & Gas Development Company Limited posts profit")] == ["OGDC"]
    assert [t for t, _ in tick("OIL AND GAS DEVELOPMENT Company wins licence")] == ["OGDC"]
    assert [t for t, _ in tick("Pakistan Petroleum signs deal")] == ["PPL"] and tick("Pakistan Petroleum signs deal")[0][1].startswith("Pakistan Petroleum")
    assert normalise("Oil & Gas") == ["oil", "and", "gas"]


def test_a_ticker_matches_only_in_capitals_and_as_a_whole_word():
    assert tick("LUCK reports record dispatches") == [("LUCK", "LUCK")]
    assert tick("Best of luck to the team") == []
    assert tick("Shares of HBL rose, while hbl bonds fell") == [("HBL", "HBL")]
    assert tick("HBLX and XHBL are not tickers") == []


def test_a_generic_word_left_after_dropping_limited_does_not_match():
    assert tick("payment systems growth slows") == []                    # "Systems Limited" is kept as a two-word name
    assert [t for t, _ in tick("Systems Limited expands in the Gulf")] == ["SYS"]


def test_several_companies_are_all_found_but_a_market_wrap_is_not_about_any_one():
    assert [t for t, _ in tick("OGDC and PPL jointly drill")] == ["OGDC", "PPL"]
    wrap = "OGDC, PPL, HBL and MCB lead gains as KSE-100 closes higher"
    assert len(MATCHER.match(wrap)) == 4 and MATCHER.tickers_for(wrap) == []
    assert MATCHER.tickers_for("Central bank keeps the policy rate unchanged") == []


# --- the collector: dating, matching, dropping --------------------------------------

def collect(tmp_path, client=None, live=True, snippet_chars=200, start=START, end=END):
    client = client or FakeQualClient()
    src = SOURCES["dawn_business"]
    src = type(src)(**{**src.__dict__, "snippet_chars": snippet_chars})
    out = NewsCollector(settings(tmp_path), client, tmp_path / "qual", live, MATCHER, now=NOW).collect(Feed("dawn_business", FEED_URL), src, start, end)
    return out, client


def test_items_are_dated_in_pakistan_time_linked_to_tickers_and_audited_by_alias(tmp_path):
    out, _ = collect(tmp_path)
    assert out.status["dawn_business"].ok and out.status["dawn_business"].entries == 8
    by_url = {}
    for i in out.items:
        by_url.setdefault(i.source_url, []).append(i)
    assert set(by_url) == {f"https://example.invalid/{p}" for p in ("story/1001", "other/2002", "story/1003", "story/1004", "story/1005", "story/1008")}
    ogdc = by_url["https://example.invalid/story/1001"][0]
    assert (ogdc.ticker, ogdc.kind, ogdc.date, ogdc.source) == ("OGDC", "news", date(2026, 11, 12), "dawn_business")
    assert ogdc.matched_alias in ("Oil & Gas Development Company Limited", "Oil and Gas Development") and ogdc.id.startswith("OGDC-NEWS-")
    assert ogdc.published_at == datetime(2026, 11, 12, 8, 52, 32, tzinfo=PKT) and ogdc.credibility == 0.7
    assert by_url["https://example.invalid/story/1005"][0].ticker == "LUCK" and by_url["https://example.invalid/story/1005"][0].matched_alias == "LUCK"
    for url in ("story/1003", "story/1004", "story/1008"):                       # no company, "luck" in lower case, a market wrap
        item = by_url["https://example.invalid/" + url][0]
        assert item.ticker == MACRO and item.matched_alias is None and item.id.startswith("MACRO-NEWS-")


def test_only_headline_link_date_source_and_a_short_snippet_are_stored(tmp_path):
    out, _ = collect(tmp_path)
    ogdc = next(i for i in out.items if i.source_url.endswith("1001"))
    assert ogdc.text.startswith("News (Dawn business RSS, 2026-11-12): Oil and Gas Development Company announces new gas discovery in Sindh - The company said")
    assert ogdc.text.endswith(" [Source: Dawn]")                                      # D31: the attribution is added after the snippet
    body = ogdc.text.split(" - ", 1)[1].removesuffix(" [Source: Dawn]")
    assert len(body) <= 200 and "no reserves estimate" not in ogdc.text            # the rest of the article is not kept
    none, _ = collect(tmp_path / "n", snippet_chars=0)
    assert next(i for i in none.items if i.source_url.endswith("1001")).text.removesuffix(" [Source: Dawn]").endswith("announces new gas discovery in Sindh")


def test_undated_and_future_dated_entries_are_dropped_and_the_window_is_respected(tmp_path):
    out, _ = collect(tmp_path)
    urls = {i.source_url for i in out.items}
    assert not any(u.endswith(("1006", "1007")) for u in urls)
    assert any("without a readable pubDate" in w for w in out.warnings) and any("dated after its feed was fetched" in w for w in out.warnings)
    late, _ = collect(tmp_path / "w", start=date(2026, 11, 11), end=date(2026, 11, 11))
    assert {i.source_url[-4:] for i in late.items} == {"1003"}                   # only the item published on Nov 11


def test_a_stale_feed_is_dropped_and_said_so(tmp_path):
    out, _ = collect(tmp_path)
    assert out.status["dawn_business"].ok
    c = NewsCollector(settings(tmp_path / "s"), FakeQualClient(), tmp_path / "s" / "qual", True, MATCHER, stale_days=-1, now=NOW)
    stale = c.collect(Feed("dawn_business", FEED_URL), SOURCES["dawn_business"], START, END)
    assert not stale.status["dawn_business"].ok and "STALE" in stale.status["dawn_business"].message and stale.items == []


def test_history_builds_up_from_every_cached_copy_of_a_feed(tmp_path):
    out, client = collect(tmp_path)
    first = {i.id for i in out.items}
    # a second, later copy of the feed with one new story; the old copy stays in the cache
    from app.data.fetch.cache import PageCache
    feed = read("dawn_feed.xml").replace("</channel>", '<item><title>New story about cement exports</title><link>https://example.invalid/story/1009</link><guid>1009</guid>'
                                          '<pubDate>Thu, 12 Nov 2026 11:30:00 +0500</pubDate><description>x</description></item></channel>')
    PageCache(tmp_path / "qual" / "news" / "dawn_business", suffix=".xml").put("feed", feed, FEED_URL, datetime(2026, 11, 12, 7, 30, tzinfo=NOW.tzinfo))
    again, _ = collect(tmp_path, client=FakeQualClient(live=False), live=False)
    assert first < {i.id for i in again.items} and any(i.source_url.endswith("1009") for i in again.items)
    assert again.status["dawn_business"].copies == 2


def test_cache_only_with_nothing_cached_reports_missing_and_makes_no_request(tmp_path):
    out, client = collect(tmp_path, client=FakeQualClient(live=False), live=False)
    assert out.items == [] and "nothing cached" in out.missing[0] and client.calls == []


# --- de-duplication ---------------------------------------------------------------

def news_item(id_, title, day=date(2026, 11, 12), ticker="OGDC", source="dawn_business", url=None, hour=9, kind="news"):
    return EvidenceItem(id=id_, ticker=ticker, source=source, source_url=url or f"https://example.invalid/{id_}", kind=kind, date=day,
                        text=title, details={"title": title}, published_at=datetime(day.year, day.month, day.day, hour, 0, tzinfo=PKT))


def test_the_same_story_in_two_papers_becomes_one_event_listing_both_sources():
    a = news_item("A", "OGDC announces new gas discovery in Sindh", source="dawn_business", hour=9)
    b = news_item("B", "OGDC announces gas discovery in Sindh - Other Paper", source="other_paper", hour=11)
    out, rep = dedupe([b, a])
    assert len(out) == 1 and out[0].id == "A" and rep.clusters == 1 and rep.dropped == {"B": "A"}
    assert [s.source for s in out[0].sources] == ["dawn_business", "other_paper"] and out[0].details["reports"] == 2
    assert out[0].sources[1].url == "https://example.invalid/B" and out[0].details["merged_ids"] == "B"


def test_different_stories_other_tickers_other_days_and_other_kinds_are_not_merged():
    base = news_item("A", "OGDC announces new gas discovery in Sindh")
    others = [news_item("B", "OGDC reports quarterly profit growth"),                                  # different story
              news_item("C", "OGDC announces new gas discovery in Sindh", ticker="PPL"),             # ticker isolation
              news_item("D", "OGDC announces new gas discovery in Sindh", day=date(2026, 11, 5)),    # a week earlier
              news_item("E", "OGDC announces new gas discovery in Sindh", kind="announcement")]      # another kind
    out, rep = dedupe([base, *others])
    assert len(out) == 5 and rep.merged == 0


def test_repeated_announcements_need_an_identical_title_and_keep_the_earliest():
    first = news_item("ANN-1", "Material Information", kind="announcement", hour=16)
    repeat = news_item("ANN-2", "Material Information", kind="announcement", hour=17)
    other = news_item("ANN-3", "Material Information about the board", kind="announcement")
    out, rep = dedupe([repeat, other, first], threshold=1.0, window_days=5)
    assert {i.id for i in out} == {"ANN-1", "ANN-3"} and rep.dropped == {"ANN-2": "ANN-1"}
    short = dedupe([news_item("S1", "Notice", kind="announcement"), news_item("S2", "Notice", kind="announcement")], threshold=1.0)[0]
    assert len(short) == 1                                                                              # identical short titles still repeat


def test_title_tokens_ignore_case_punctuation_stop_words_and_a_source_suffix():
    assert title_tokens("The OGDC finds gas - Dawn News") == title_tokens("OGDC finds Gas!") == frozenset({"ogdc", "finds", "gas"})
    assert jaccard(frozenset(), frozenset({"a"})) == 0.0 and jaccard(frozenset({"a", "b"}), frozenset({"b", "c"})) == pytest.approx(1 / 3)
