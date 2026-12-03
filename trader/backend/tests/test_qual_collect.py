"""The qualitative collector, the snapshot and the API, with fakes only: terms switch, independent failures, refusals,
no look-ahead, ticker isolation, cache-only rebuilds with the same hash, and an API that never fetches live."""

import hashlib
import json
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.data.build_snapshot import build
from app.data.fetch.client import PoliteClient, Throttle
from app.data.fetch.errors import BlockedError, ServerError
from app.data.qual.collect import collect_qual
from app.data.qual.registry import SOURCES, SourceDisallowed, SourceGuard
from app.data.quant.prices import PriceLoader, PriceService
from app.data.tickers import load_universe
from app.evidence.snapshot import write_snapshot
from app.main import create_app
from app.schemas import MACRO, EvidenceBundle
from tests.qual_helpers import END, NOW, START, FakeQualClient, calendar
from tests.quant_helpers import UNIVERSE, FakeTime, PerSymbolSource, make_prices, settings

TICKERS = ["OGDC", "HBL"]


def run(tmp_path, client=None, live=True, tickers=TICKERS, guard=None, st=None, start=START, end=END, **kw):
    client = client or FakeQualClient(live=live)
    st = st or settings(tmp_path)
    return collect_qual(st, tickers, start, end, live, universe=load_universe(), calendar=calendar(), client=client, guard=guard, now=NOW, **kw), client


def digest(items) -> str:
    body = "".join(json.dumps(i.model_dump(mode="json"), sort_keys=True, ensure_ascii=False) + "\n" for i in sorted(items, key=lambda i: (i.ticker, i.date, i.id)))
    return hashlib.sha256(body.encode()).hexdigest()


# --- the whole collection -----------------------------------------------------------

def test_every_source_contributes_and_the_report_counts_items_per_source_and_kind(tmp_path):
    res, _ = run(tmp_path)
    rep = {k: v.status for k, v in res.sources.items()}
    assert rep["psx_announcements"] == rep["psx_results"] == rep["dawn_business"] == rep["gdelt_tone"] == "ok"
    counts = res.counts()
    assert counts["psx_announcements"] == {"announcement": 6}          # OGDC 4 events after merging the repeated posting + HBL 2
    assert counts["psx_results"] == {"filing": 3}                       # OGDC unconsolidated + consolidated, HBL
    assert counts["dawn_business"] == {"news": 4}                       # OGDC (the two reports of one story are one event), 3 MACRO; LUCK is outside this run
    assert counts["gdelt_tone"] == {"tone": 20}                         # 5 queries x 4 finished days
    assert res.dedupe["announcements"]["clusters"] == 1 and res.dedupe["news"]["clusters"] == 1
    merged = next(i for i in res.items if i.kind == "news" and i.ticker == "OGDC")
    assert len(merged.sources) == 2 and merged.details["reports"] == 2
    assert res.manifest()["sources"]["gdelt_tone"]["by_kind"] == {"tone": 20}


def test_the_manifest_holds_numbers_and_reasons_never_item_text(tmp_path):
    res, _ = run(tmp_path)
    text = json.dumps(res.manifest(), default=str)
    assert "gas discovery" not in text and "Material Information" not in text and "earnings per share" not in text


# --- the terms switch ---------------------------------------------------------------

def test_a_source_marked_disallowed_is_never_called(tmp_path):
    sources = {**SOURCES, "dawn_business": type(SOURCES["dawn_business"])(**{**SOURCES["dawn_business"].__dict__, "allowed": False, "decision": "terms forbid"})}
    guard = SourceGuard(settings(tmp_path), sources)
    res, client = run(tmp_path, guard=guard)
    assert client.calls_to("dawn.com") == 0 and res.sources["dawn_business"].status == "skipped" and "terms forbid" in res.sources["dawn_business"].message
    assert res.sources["psx_results"].status == "ok"                                     # the others carried on
    with pytest.raises(SourceDisallowed):
        guard.check("dawn_business")


def test_the_registry_skips_the_refused_sources_and_never_requests_them(tmp_path):
    res, client = run(tmp_path)
    for sid in ("tribune_business", "brecorder_business", "profit_business", "mettis_business", "thenews_business", "fipi_lipi"):
        assert res.sources[sid].status == "skipped" and "SKIPPED" in res.sources[sid].message
    assert not any(h in url for _, url, _ in client.calls for h in ("tribune", "brecorder", "profit.pakistantoday", "mettis", "thenews", "nccpl", "scstrade"))
    assert all(SOURCES[s].terms_read_on == "2026-11-12" for s in ("tribune_business", "fipi_lipi", "gdelt_tone"))


def test_a_source_can_be_switched_off_in_settings(tmp_path):
    st = settings(tmp_path, qual_disabled_sources="gdelt_tone, psx_announcements")
    res, client = run(tmp_path, st=st)
    assert res.sources["gdelt_tone"].status == res.sources["psx_announcements"].status == "skipped"
    assert client.calls_to("gdeltproject") == 0 and client.calls_to("/announcements") == 0 and client.calls_to("/company/") == 0
    assert res.sources["psx_results"].status == "ok"


# --- failures and refusals ----------------------------------------------------------

def test_one_failing_source_does_not_stop_the_others(tmp_path):
    res, _ = run(tmp_path, client=FakeQualClient(errors={"dawn.com": ServerError("HTTP 500")}))
    assert res.sources["dawn_business"].status == "failed" and "ServerError" in res.sources["dawn_business"].message
    assert {k for k, v in res.sources.items() if v.status == "ok"} == {"psx_announcements", "psx_results", "gdelt_tone"}
    assert res.counts()["psx_announcements"] and res.counts()["gdelt_tone"]


def test_an_unexpected_error_in_one_source_is_recorded_not_raised(tmp_path):
    res, _ = run(tmp_path, client=FakeQualClient(errors={"gdeltproject": ValueError("bug")}))
    assert res.sources["gdelt_tone"].status == "failed" and "ValueError" in res.sources["gdelt_tone"].message
    assert res.sources["dawn_business"].status == "ok"


def test_a_refusal_stops_every_source_of_that_operator_but_nobody_else(tmp_path):
    client = FakeQualClient(errors={"dps.psx.com.pk": BlockedError("HTTP 403")})
    res, _ = run(tmp_path, client=client)
    assert res.sources["psx_announcements"].status == "refused" and res.blocked and "HTTP 403" in res.blocked[0]
    assert res.sources["psx_results"].status == "skipped" and "refused an earlier request" in res.sources["psx_results"].message
    assert client.calls_to("www.psx.com.pk") == 0                                          # not asked after the refusal
    assert client.calls_to("dps.psx.com.pk") == 1                                          # one refused request, no retry, no other route
    assert res.sources["dawn_business"].status == res.sources["gdelt_tone"].status == "ok"


def test_a_refusal_after_some_items_keeps_them_and_still_stops_the_operator(tmp_path):
    client = FakeQualClient(errors={"IMF+Pakistan": BlockedError("HTTP 429")})
    res, _ = run(tmp_path, client=client)
    g = res.sources["gdelt_tone"]
    assert g.status == "refused" and g.items == 8 and any(b.startswith("gdelt_tone:") for b in res.blocked)       # PAKECON + SBP, 4 days each, kept
    assert res.sources["dawn_business"].status == "ok" and res.sources["psx_results"].status == "ok"


def test_with_live_off_nothing_is_requested_and_every_source_says_it_has_no_cache(tmp_path):
    res, client = run(tmp_path, client=FakeQualClient(live=False), live=False)
    assert client.calls == [] and res.items == []
    assert {k: v.status for k, v in res.sources.items() if k in ("psx_announcements", "psx_results", "dawn_business", "gdelt_tone")} == {
        "psx_announcements": "not cached", "psx_results": "not cached", "dawn_business": "not cached", "gdelt_tone": "not cached"}
    assert res.missing


def test_the_real_client_refuses_to_request_anything_when_live_is_off(tmp_path):
    class Spy:
        calls = 0

        def get(self, *a, **k):
            Spy.calls += 1

        post = get
    client = PoliteClient(settings(tmp_path), session=Spy(), live=False)
    res = collect_qual(settings(tmp_path), TICKERS, START, END, False, universe=load_universe(), calendar=calendar(), client=client, now=NOW)
    assert Spy.calls == 0 and res.items == []


# --- as-of and isolation --------------------------------------------------------------

def bundle_items(res, ticker, as_of):
    return tuple(i for i in res.items if i.ticker in (ticker, MACRO) and i.date <= as_of)


def test_a_bundle_for_as_of_holds_only_items_dated_on_or_before_it_and_the_class_refuses_later_ones(tmp_path):
    res, _ = run(tmp_path)
    as_of = date(2026, 11, 10)
    b = EvidenceBundle(ticker="OGDC", as_of=as_of, items=bundle_items(res, "OGDC", as_of))
    assert b.items and max(i.date for i in b.items) == as_of
    assert "OGDC-ANN-900101" in b.ids()                       # published 4:45 PM on 10 Nov, after the close: the decision is made after the close of as_of
    kinds = {i.kind for i in b.items}
    assert {"announcement", "filing", "tone", "news"} <= kinds
    with pytest.raises(ValueError, match="look-ahead"):
        EvidenceBundle(ticker="OGDC", as_of=as_of, items=tuple(i for i in res.items if i.ticker in ("OGDC", MACRO)))
    earlier = bundle_items(res, "OGDC", date(2026, 11, 9))
    assert all(i.date <= date(2026, 11, 9) for i in earlier) and "OGDC-ANN-900101" not in {i.id for i in earlier}


def test_global_tone_for_a_day_is_not_visible_on_that_day(tmp_path):
    res, _ = run(tmp_path)
    tone = [i for i in res.items if i.kind == "tone" and i.ticker == MACRO]
    assert tone and all(i.date > date.fromisoformat(i.details["observation_date"]) for i in tone)
    on_9th = [i for i in tone if i.date <= date(2026, 11, 9)]
    assert all(date.fromisoformat(i.details["observation_date"]) < date(2026, 11, 9) for i in on_9th)


def test_ticker_isolation_a_bundle_never_holds_another_tickers_items(tmp_path):
    res, _ = run(tmp_path)
    assert {i.ticker for i in res.items} <= {"OGDC", "HBL", MACRO}                         # LUCK's story and the PPL / SYS rows are not part of this run
    b = EvidenceBundle(ticker="HBL", as_of=END, items=bundle_items(res, "HBL", END))
    assert {i.ticker for i in b.items} <= {"HBL", MACRO} and any(i.ticker == "HBL" for i in b.items)
    foreign = next(i for i in res.items if i.ticker == "OGDC")
    with pytest.raises(ValueError, match="ticker isolation"):
        EvidenceBundle(ticker="HBL", as_of=END, items=(foreign,))
    more, _ = run(tmp_path / "m", tickers=["OGDC", "HBL", "LUCK", "PPL", "SYS"])
    assert {"LUCK", "PPL", "SYS"} <= {i.ticker for i in more.items}                         # asked for, so now present


# --- the snapshot: cache-only rebuilds give the same hash ----------------------------

def qual_build(tmp_path, name, live, client, start=START, end=END, qual_only=None, macro=None):
    st = settings(tmp_path)
    t = FakeTime()
    prices = {"OGDC": make_prices(200, last=date(2026, 11, 12), start_close=100, step=0.3), "HBL": make_prices(200, last=date(2026, 11, 12), start_close=50, step=0.1),
              "KSE100": make_prices(200, last=date(2026, 11, 12), start_close=40000, step=50)}
    svc = PriceService(PriceLoader(st, PerSymbolSource("psx_dps", prices), True, Throttle(0, t.sleep, t.clock), now=lambda: datetime(2026, 11, 13, 12, tzinfo=timezone.utc)))
    upath = tmp_path / "universe.json"
    upath.write_text(json.dumps(UNIVERSE), encoding="utf-8")
    res = build(st, svc, macro, TICKERS, start, end, universe_path=upath, log=lambda *_: None, qual=True, qual_live=live, qual_client=client, now=NOW,
                qual_only=qual_only)
    folder = write_snapshot(res.items, tmp_path / "snapshots" / name, meta=res.meta, raw_files=res.raw_files)
    return folder, res


def test_a_cache_only_rebuild_gives_the_same_items_and_the_same_hash(tmp_path):
    live_client = FakeQualClient()
    f1, r1 = qual_build(tmp_path, "one", True, live_client)
    assert live_client.calls                                                             # the first build fetched
    off = FakeQualClient(live=False)
    f2, r2 = qual_build(tmp_path, "two", False, off)
    assert off.calls == [] and not r2.missing
    m1, m2 = (json.loads((f / "manifest.json").read_text(encoding="utf-8")) for f in (f1, f2))
    assert m1["items_sha256"] == m2["items_sha256"] and m1["item_count"] == m2["item_count"]
    assert (f1 / "items.jsonl").read_bytes() == (f2 / "items.jsonl").read_bytes()
    assert m1["qual"]["included"] and m1["qual"]["sources"]["gdelt_tone"]["status"] == "ok" and m1["items_by_kind"]["tone"] == 20
    assert "gas discovery" not in (f1 / "manifest.json").read_text(encoding="utf-8")


def test_a_build_reads_every_cached_copy_whatever_window_it_was_fetched_for(tmp_path):
    # the page cache is keyed by the window a run asked for; the builder must not need the same window again (a year-long build reads the backfill)
    f1, r1 = qual_build(tmp_path, "wide", True, FakeQualClient())
    off = FakeQualClient(live=False)
    f2, r2 = qual_build(tmp_path, "other-window", False, off, start=date(2026, 11, 2), end=END)          # a different window, nothing cached under its key
    assert off.calls == [] and not r2.missing
    ids2 = {i.id for i in r2.items if i.kind in ("announcement", "filing", "news", "tone")}
    assert ids2 and ids2 <= {i.id for i in r1.items} and any(i.kind == "announcement" for i in r2.items)
    assert all(i.date >= date(2026, 11, 2) for i in r2.items if i.kind in ("announcement", "filing", "news", "tone"))


def test_a_live_build_refreshes_only_the_sources_it_is_told_to(tmp_path):
    client = FakeQualClient()
    _, res = qual_build(tmp_path, "gd", True, client, qual_only={"gdelt_tone"})
    assert client.calls and all("gdelt" in url.lower() for _, url, _ in client.calls)           # no announcement, results or news request was made
    assert res.meta["qual"]["live_fetch"]["refreshed"] == ["gdelt_tone"]
    assert not any(i.kind == "announcement" for i in res.items)                                 # nothing cached for them yet, and none was asked for


def test_a_combined_build_with_prices_macro_and_qualitative_items_has_no_duplicate_ids(tmp_path):
    from app.data.quant.calendar import TradingCalendar
    from app.data.quant.macro import MacroLoader
    from tests.quant_helpers import FakeMacroClient
    st = settings(tmp_path)
    macro = MacroLoader(st, FakeMacroClient(), TradingCalendar(), tmp_path / "cache", live=True, now=lambda: NOW)
    f, res = qual_build(tmp_path, "combined", True, FakeQualClient(), macro=macro)
    ids = [i.id for i in res.items]
    assert len(ids) == len(set(ids)) and {"price", "indicator", "macro", "announcement", "filing", "news", "tone"} <= {i.kind for i in res.items}


def test_a_cache_only_build_with_nothing_cached_lists_what_is_missing(tmp_path):
    _, res = qual_build(tmp_path, "empty", False, FakeQualClient(live=False))
    assert len([m for m in res.missing if m.startswith("qualitative:")]) >= 4


def test_a_source_missing_from_the_cache_is_a_warning_when_others_have_items_so_a_partly_refused_build_can_be_rebuilt(tmp_path):
    flaky = FakeQualClient(errors={"IMF+Pakistan": BlockedError("HTTP 429")})
    f1, r1 = qual_build(tmp_path, "partial", True, flaky)
    off = FakeQualClient(live=False)
    f2, r2 = qual_build(tmp_path, "partial-again", False, off)
    assert not r1.missing and not r2.missing and off.calls == []
    assert any("qualitative source not cached" in w and "IMFPAK" in w for w in r2.warnings)
    h = [json.loads((f / "manifest.json").read_text(encoding="utf-8"))["items_sha256"] for f in (f1, f2)]
    assert h[0] == h[1]


def test_digest_is_stable_across_two_collections_of_the_same_cache(tmp_path):
    a, _ = run(tmp_path)
    b, _ = run(tmp_path, client=FakeQualClient(live=False), live=False)
    assert digest(a.items) == digest(b.items) and a.items


# --- the API --------------------------------------------------------------------------

@pytest.fixture
def api(tmp_path):
    qual_build(tmp_path, "q", True, FakeQualClient())
    st = settings(tmp_path, live_fetch=True)                  # live is ON in settings: the API must still never fetch
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    return TestClient(app)


def test_news_is_newest_first_own_ticker_only_and_respects_as_of_and_limit(api):
    body = api.get("/tickers/OGDC/news").json()
    # this snapshot's universe has two stocks, so the "four companies" market wrap names only two and is kept per ticker
    assert body["ticker"] == "OGDC" and body["as_of"] == "2026-11-12" and body["count"] == 2 and "scores come from the scoring step" in body["note"]
    item = body["items"][0]
    assert item["kind"] == "news" and item["source_url"].startswith("https://") and item["date"] == "2026-11-12" and item["matched_alias"]
    assert [i["date"] for i in body["items"]] == ["2026-11-12", "2026-11-09"]
    assert [i["date"] for i in api.get("/tickers/OGDC/news", params={"as_of": "2026-11-11"}).json()["items"]] == ["2026-11-09"]
    assert api.get("/tickers/OGDC/news", params={"as_of": "2026-11-08"}).json()["items"] == []
    assert api.get("/tickers/OGDC/news", params={"limit": 1}).json()["count"] == 1
    wide = api.get("/tickers/OGDC/news", params={"include_market": "true", "limit": 3}).json()
    assert wide["count"] == 3 and [i["date"] for i in wide["items"]] == sorted((i["date"] for i in wide["items"]), reverse=True)
    assert {i["ticker"] for i in wide["items"]} == {"OGDC", MACRO}
    assert api.get("/tickers/HBL/news").json()["count"] == 1


def test_announcements_return_announcements_and_filings_with_their_fields(api):
    body = api.get("/tickers/OGDC/announcements").json()
    kinds = {i["kind"] for i in body["items"]}
    assert kinds == {"announcement", "filing"} and body["count"] == 6
    ann = next(i for i in body["items"] if i["id"] == "OGDC-ANN-900103")
    assert ann["category"] == "Board Meetings" and ann["published_at"].startswith("2026-11-05T11:02:00+05:00") and ann["source_url"].endswith("900103.pdf")
    filing = next(i for i in body["items"] if i["kind"] == "filing" and "UNCONSOLIDATED" in i["id"])
    assert filing["details"]["ex_dividend_date"] == "2026-11-11" and filing["value"] == 26.8
    early = api.get("/tickers/OGDC/announcements", params={"as_of": "2026-10-30", "limit": 2}).json()
    assert early["count"] == 2 and all(i["date"] <= "2026-10-30" for i in early["items"])


def test_flows_report_why_there_are_none(api):
    body = api.get("/market/flows").json()
    assert body["available"] is False and body["items"] == [] and "nccpl" in body["reason"].lower() and "scstrade" in body["reason"].lower()


def test_errors_are_404_422_and_503_as_before(api, tmp_path):
    for url in ("/tickers/NOPE/news", "/tickers/NOPE/announcements"):
        assert api.get(url).status_code == 404
    r = api.get("/tickers/PPL/news")                                          # in the universe, not in this snapshot
    assert r.status_code == 503 and "PPL" in r.json()["detail"] and api.get("/tickers/PPL/announcements").status_code == 503
    for url in ("/tickers/OGDC/news?limit=0", "/tickers/OGDC/news?limit=999", "/tickers/OGDC/announcements?as_of=soon", "/market/flows?as_of=11/05/2026"):
        assert api.get(url).status_code == 422
    from tests.quant_helpers import build_test_snapshot
    (tmp_path / "plain").mkdir()
    st, folder, *_ = build_test_snapshot(tmp_path / "plain")                       # a snapshot built without --qual
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    r = TestClient(app).get("/tickers/OGDC/news")
    assert r.status_code == 503 and "--qual" in r.json()["detail"]
    empty = settings(tmp_path / "none")
    app2 = create_app(empty)
    app2.dependency_overrides[get_settings] = lambda: empty
    assert TestClient(app2).get("/market/flows").status_code == 503


def test_the_api_never_fetches_live(api, monkeypatch):
    calls = []
    monkeypatch.setattr(PoliteClient, "_request", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("fetched")))
    for url in ("/tickers/OGDC/news", "/tickers/OGDC/announcements", "/market/flows"):
        assert api.get(url).status_code == 200
    assert calls == []
