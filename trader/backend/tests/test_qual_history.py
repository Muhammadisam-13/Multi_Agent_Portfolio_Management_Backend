"""Backfill by calendar year (closed years never fetched twice, stop on refusal), history from every cached copy, the daily command,
and the per-call cache age."""

from datetime import date, timedelta

from app.data.fetch.cache import PageCache, load_cached
from app.data.fetch.errors import BlockedError
from app.data.qual.backfill import backfill
from app.data.qual.collect import collect_qual
from app.data.qual.collect_daily import run_daily
from app.data.qual.history import collect_history
from app.data.tickers import load_universe
from tests.qual_helpers import END, NOW, START, FakeQualClient, calendar
from tests.quant_helpers import settings


def posts(client) -> int:
    """Announcement list requests (POST); the GET of PSX's token page is not one."""
    return sum(m == "POST" and u.endswith("/announcements") for m, u, _ in client.calls)


def test_backfill_asks_one_year_at_a_time_and_stops_after_two_empty_years(tmp_path):
    st, client = settings(tmp_path), FakeQualClient()
    rep = backfill(st, ["OGDC"], 2015, END, live=True, client=client, cache_root=tmp_path / "qual", now=NOW, log=lambda *_: None)
    assert posts(client) == 3                       # 2026 (rows), 2025 and 2024 empty -> stop
    assert rep["tickers"]["OGDC"]["items"] > 0 and rep["requests"] == 3 and rep["blocked"] is None


def test_closed_years_are_never_fetched_again_and_the_open_year_only_when_stale(tmp_path):
    st = settings(tmp_path)
    backfill(st, ["OGDC"], 2015, END, True, FakeQualClient(), tmp_path / "qual", now=NOW, log=lambda *_: None)
    same_day = FakeQualClient()
    backfill(st, ["OGDC"], 2015, END, True, same_day, tmp_path / "qual", now=NOW, log=lambda *_: None)
    assert posts(same_day) == 0
    later = FakeQualClient()
    backfill(st, ["OGDC"], 2015, END, True, later, tmp_path / "qual", now=NOW + timedelta(days=10), log=lambda *_: None)
    assert posts(later) == 1                         # only the open 2026 window, the past years stay cached


def test_backfill_stops_everything_on_a_refusal(tmp_path):
    client = FakeQualClient(symbol_errors={"OGDC": BlockedError("HTTP 403")})
    rep = backfill(settings(tmp_path), ["OGDC", "HBL"], 2015, END, True, client, tmp_path / "qual", now=NOW, log=lambda *_: None)
    assert rep["blocked"].startswith("OGDC") and "HBL" not in rep["tickers"]
    assert not any(sym == "HBL" for _, _, sym in client.calls)


def test_backfill_respects_the_switch(tmp_path):
    import pytest

    from app.data.qual.registry import SourceDisallowed
    client = FakeQualClient()
    with pytest.raises(SourceDisallowed):
        backfill(settings(tmp_path, qual_disabled_sources="psx_announcements"), ["OGDC"], 2015, END, True, client, tmp_path, now=NOW)
    assert client.calls == []


def test_history_is_the_union_of_every_cached_copy_and_never_fetches(tmp_path):
    st, cache = settings(tmp_path), tmp_path / "qual"
    collect_qual(st, ["OGDC", "HBL"], START, END, True, universe=load_universe(), calendar=calendar(), client=FakeQualClient(),
                 cache_root=cache, now=NOW)                                               # a 30-day run
    backfill(st, ["OGDC"], 2015, END, True, FakeQualClient(), cache, now=NOW, log=lambda *_: None)   # and a year run of the same rows
    h = collect_history(st, ["OGDC", "HBL"], date(2015, 1, 1), END, load_universe(), calendar(), cache_root=cache)
    ann = [i for i in h.items if i.kind == "announcement" and i.source == "psx_announcements"]
    assert len({i.id for i in ann}) == len(ann) and any(i.ticker == "HBL" for i in ann)    # each document once, both windows read
    assert all("fetched_utc" in (i.details or {}) for i in h.items if i.kind in ("announcement", "filing", "news", "tone"))
    assert {i.kind for i in h.items} >= {"announcement", "filing", "news", "tone"}
    assert any(i.category for i in ann if i.ticker == "OGDC")                              # PSX tab from the cached company page


def test_history_skips_switched_off_sources(tmp_path):
    st = settings(tmp_path, qual_disabled_sources="dawn_business")
    h = collect_history(st, ["OGDC"], START, END, load_universe(), calendar(), cache_root=tmp_path / "qual")
    assert h.sources["dawn_business"].status == "skipped" and not any(i.kind == "news" for i in h.items)


def test_daily_command_without_live_fetches_nothing_and_writes_a_dated_log(tmp_path):
    client = FakeQualClient(live=False)
    log = run_daily(settings(tmp_path), live=False, client=client, now=NOW, log_dir=tmp_path / "logs", tickers=["OGDC"])
    assert client.calls == [] and (tmp_path / "logs" / "collect-2026-11-12.json").exists()
    assert log["live"] is False and set(log["sources"]) >= {"psx_announcements", "psx_results", "dawn_business", "gdelt_tone"}


def test_daily_command_live_asks_gdelt_only_for_market_queries_by_default(tmp_path):
    client = FakeQualClient()
    log = run_daily(settings(tmp_path), live=True, client=client, now=NOW, log_dir=tmp_path / "logs", tickers=["OGDC"])
    gd = [u for _, u, _ in client.calls if "gdeltproject" in u]
    assert len(gd) == 6 and log["sources"]["gdelt_tone"]["status"] == "ok"
    assert client.calls_to("dawn.com") == 1 and posts(client) == 1
    again = run_daily(settings(tmp_path), live=True, client=FakeQualClient(), now=NOW, log_dir=tmp_path / "logs", tickers=["OGDC"])
    assert again["log_path"].endswith(".json") and again["log_path"] != log["log_path"]          # a second run never overwrites the log


def test_load_cached_max_age_override(tmp_path):
    st = settings(tmp_path)
    cache = PageCache(tmp_path / "c")
    calls = []
    fetch = lambda: calls.append(1) or "x"                                                    # noqa: E731
    load_cached("ns", "u", st, True, cache, fetch, lambda t: None, now=NOW)
    load_cached("ns", "u", st, True, cache, fetch, lambda t: None, now=NOW + timedelta(days=400), max_age_hours=float("inf"))
    assert len(calls) == 1
    load_cached("ns", "u", st, True, cache, fetch, lambda t: None, now=NOW + timedelta(days=2))
    assert len(calls) == 2
