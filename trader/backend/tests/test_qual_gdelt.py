"""GDELT DOC 2.0 parsing, daily aggregation and the one-day lag, on hand-written answers (tests/fixtures/qual)."""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.data.fetch.errors import BlockedError, StructureChangedError
from app.data.qual.gdelt import MACRO_QUERIES, GdeltTone, api_url, daily, parse_timeline, queries_for
from app.data.tickers import load_universe
from app.schemas import MACRO
from tests.qual_helpers import END, NOW, START, FakeQualClient, calendar, read
from tests.quant_helpers import settings

U = lambda y, m, d, h=0: datetime(y, m, d, h, tzinfo=timezone.utc)      # noqa: E731


def test_a_timeline_answer_is_parsed_and_an_empty_one_means_no_articles():
    pts = parse_timeline(read("gdelt_tone.json"))
    assert pts[0] == (U(2026, 11, 5), -2.0) and len(pts) == 5
    assert parse_timeline("") == [] and parse_timeline("{}") == [] and parse_timeline('{"timeline": []}') == []
    for bad in ("<html>busy</html>", '{"other": 1}', '{"timeline": [{"data": [{"date": "2026-11-05", "value": 1}]}]}'):
        with pytest.raises(StructureChangedError):
            parse_timeline(bad)


def test_steps_inside_a_day_are_weighted_by_their_article_counts_and_empty_days_vanish():
    tone = [(U(2026, 11, 5, 0), -4.0), (U(2026, 11, 5, 12), 2.0), (U(2026, 11, 6, 0), 3.0)]
    counts = [(U(2026, 11, 5, 0), 30.0), (U(2026, 11, 5, 12), 10.0), (U(2026, 11, 6, 0), 0.0)]
    out = daily(tone, counts)
    assert out == {date(2026, 11, 5): (pytest.approx(-2.5), 40)}                 # (-4*30 + 2*10) / 40; day 6 has no articles


def test_queries_are_the_fixed_phrases_plus_the_first_alias_of_each_ticker():
    qs = queries_for(load_universe(), ["OGDC", "SYS", "NOPE"])
    assert [(q.ticker, q.key, q.query) for q in qs[:3]] == [(MACRO, k, v) for k, v in MACRO_QUERIES.items()]
    assert MACRO_QUERIES == {"PAKECON": '"Pakistan economy"', "SBP": '"State Bank of Pakistan"', "IMFPAK": '"IMF Pakistan"'}
    assert [(q.ticker, q.query) for q in qs[3:]] == [("OGDC", '"Oil and Gas Development"'), ("SYS", '"Systems Limited"')]
    url = api_url('"Pakistan economy"', "timelinetone", U(2026, 10, 1), U(2026, 11, 1))
    assert "mode=timelinetone" in url and "format=json" in url and "%22Pakistan+economy%22" in url and "startdatetime=20261001000000" in url


def run(tmp_path, tickers=("OGDC",), client=None, live=True, start=START, end=END, now=NOW):
    client = client or FakeQualClient(live=live)
    return GdeltTone(settings(tmp_path), client, tmp_path / "qual", live, load_universe(), calendar(), now=now).collect(list(tickers), start, end), client


def test_the_value_for_a_utc_day_is_dated_the_next_trading_day_and_cites_gdelt(tmp_path):
    out, _ = run(tmp_path)
    macro = [i for i in out.items if i.id.startswith("MACRO-TONE-PAKECON-")]
    by_obs = {i.details["observation_date"]: i for i in macro}
    assert set(by_obs) == {"2026-11-05", "2026-11-06", "2026-11-09", "2026-11-10"}           # Nov 12 was not a finished day at the fetch
    assert by_obs["2026-11-05"].date == date(2026, 11, 6)                                    # Thursday -> Friday
    assert by_obs["2026-11-06"].date == date(2026, 11, 9)                                    # Friday -> Monday
    assert by_obs["2026-11-10"].date == date(2026, 11, 11)
    i = by_obs["2026-11-06"]
    assert (i.kind, i.ticker, i.source, i.value, i.values) == ("tone", MACRO, "gdelt_tone", -1.0, {"tone": -1.0, "articles": 20.0})
    assert "Source: The GDELT Project (https://www.gdeltproject.org/)" in i.text and i.details["query"] == '"Pakistan economy"'
    assert out.status["MACRO:PAKECON"].startswith("ok (5 days")


def test_company_queries_give_per_ticker_items_and_each_item_is_dated_after_its_day(tmp_path):
    out, _ = run(tmp_path, tickers=("OGDC", "HBL"))
    per = [i for i in out.items if i.ticker == "OGDC"]
    assert per and all(i.id.startswith("OGDC-TONE-CO-") and i.details["query"] == '"Oil and Gas Development"' for i in per)
    assert all(i.date > date.fromisoformat(i.details["observation_date"]) for i in out.items)    # never visible on the day itself
    assert len({i.id for i in out.items}) == len(out.items)


def test_items_outside_the_window_are_not_made(tmp_path):
    out, _ = run(tmp_path, start=date(2026, 11, 9), end=date(2026, 11, 9))
    assert {i.date for i in out.items} == {date(2026, 11, 9)}


def test_a_window_older_than_three_months_is_clipped_and_says_so(tmp_path):
    out, client = run(tmp_path, start=date(2026, 5, 1), end=END)
    assert any("covers only the last 88 days" in w for w in out.warnings)
    first_url = next(u for m, u, _ in client.calls if "gdeltproject" in u)
    assert "startdatetime=2026081" in first_url or "startdatetime=202608" in first_url or "startdatetime=202609" in first_url


def test_a_failing_query_does_not_stop_the_others(tmp_path):
    flaky = FakeQualClient(errors={"Pakistan+economy": StructureChangedError("busy")})
    out, _ = run(tmp_path, client=flaky)
    assert out.status["MACRO:PAKECON"].startswith("failed") and out.status["MACRO:SBP"].startswith("ok") and out.items and out.blocked is None


def test_a_refusal_keeps_the_queries_already_made_and_asks_for_nothing_more(tmp_path):
    refused = FakeQualClient(errors={"IMF+Pakistan": BlockedError("HTTP 429")})
    out, _ = run(tmp_path, tickers=("OGDC",), client=refused)
    assert out.blocked == "HTTP 429" and out.status["MACRO:IMFPAK"].startswith("refused")
    assert {i.id.split("-TONE-")[1].split("-")[0] for i in out.items} == {"PAKECON", "SBP"}      # the two earlier queries are kept
    assert "OGDC:CO" not in out.status                                                              # never asked after the refusal
    assert refused.calls_to("IMF+Pakistan") == 1 and refused.calls_to("gdeltproject") == 5          # 2 queries x 2 modes + the refused one


def test_cache_only_reads_the_cache_and_a_rebuild_gives_the_same_items(tmp_path):
    live, _ = run(tmp_path)
    off = FakeQualClient(live=False)
    again, _ = run(tmp_path, client=off, live=False, now=NOW + timedelta(days=1))
    assert off.calls == [] and [i.model_dump() for i in again.items] == [i.model_dump() for i in live.items]
    empty, c = run(tmp_path / "e", client=FakeQualClient(live=False), live=False)
    assert empty.items == [] and len(empty.missing) == 4 and c.calls == []


def test_gdelt_requests_are_spaced_wider_than_the_default_and_the_shared_throttle_is_restored(tmp_path):
    from app.data.fetch.client import PoliteClient

    class Session:
        def get(self, url, headers=None, timeout=None, params=None):
            class R:
                status_code, text, content = 200, read("gdelt_volume.json" if "timelinevolraw" in url else "gdelt_tone.json"), b""
            return R()

    waits = []
    st = settings(tmp_path, fetch_min_interval_s=5.0)
    client = PoliteClient(st, session=Session(), sleep=waits.append, clock=lambda: 0.0, live=True)
    GdeltTone(st, client, tmp_path / "qual", True, load_universe(), calendar(), now=NOW).collect([], START, END)
    assert waits and all(w == 10.0 for w in waits) and client.throttle.min_interval_s == 5.0      # the clock never moves: every gap is the full interval
