# Adapted from Multi_Agent_Portfolio_Management_Backend/tests/test_prices.py, test_price_loader.py (commit ac2b73f):
# the loader now wraps any PriceSource (FakeSource here), validate_prices -> validate_history, items are Pydantic, and the
# cache is per source. New: today's unfinished row, staleness, fallback policy (PriceService), unadjusted-jump text.
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from app.data.fetch.client import Throttle
from app.data.fetch.errors import (
    BlockedError,
    CacheMiss,
    LiveFetchDisabled,
    ServerError,
    StructureChangedError,
)
from app.data.quant.prices import PriceCache, PriceLoader, PriceService, prices_to_items, slice_prices, validate_history
from tests.quant_helpers import NOW, FakeSource, FakeTime, make_prices, settings


def raw_frame():
    # newest first, like psxdata returns it
    return pd.DataFrame({
        "date": pd.to_datetime(["2026-11-06", "2026-11-05", "2026-11-04"]),
        "open": [217.5, 218.0, 215.0], "high": [226.0, 222.49, 219.0], "low": [216.75, 216.11, 214.0],
        "close": [221.19, 217.29, 218.0], "volume": pd.array([9560957, 6966647, 100], dtype="Int64"),
        "is_anomaly": [False, False, True],
    })


# --- validate_history -------------------------------------------------------------------

def test_validate_sorts_oldest_first_and_keeps_columns():
    df, warnings = validate_history(raw_frame(), "OGDC", now=NOW)
    assert list(df["date"]) == [date(2026, 11, 4), date(2026, 11, 5), date(2026, 11, 6)]
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume", "is_anomaly"]
    assert warnings == []


@pytest.mark.parametrize("bad, match", [
    (raw_frame().iloc[0:0], "no price rows"),
    (raw_frame().drop(columns=["close"]), "missing columns"),
    (pd.concat([raw_frame(), raw_frame().iloc[[0]].assign(close=1.0)]), "different values"),
    (raw_frame().assign(close=[221.19, 0.0, 218.0]), "non-positive"),
    (raw_frame().assign(date=pd.to_datetime(["2026-11-12", "2026-11-05", "2026-11-04"])), "implausible"),   # after today
])
def test_validate_rejects_bad_frames(bad, match):
    with pytest.raises(StructureChangedError, match=match):
        validate_history(bad, "OGDC", now=NOW)


def test_identical_duplicate_rows_are_dropped_with_a_warning():
    df, warnings = validate_history(pd.concat([raw_frame(), raw_frame().iloc[[0, 0]]]), "KSE100", now=NOW)
    assert len(df) == 3 and "dropped 2 identical duplicate row(s)" in warnings[0]


def test_a_rejected_response_is_kept_for_diagnosis_but_not_cached(tmp_path):
    bad = pd.concat([make_prices(5), make_prices(5).iloc[[0]].assign(close=1.0)])
    pl, _, _ = loader(tmp_path, bad)
    with pytest.raises(StructureChangedError):
        pl.load_history("KSE100", "index")
    assert len(list((tmp_path / "cache" / "prices" / "fake" / "rejected").glob("KSE100-*.csv"))) == 1
    assert not (tmp_path / "cache" / "prices" / "fake" / "KSE100.csv").exists()


def test_anomaly_is_recomputed_from_ohlc_consistency():
    df = raw_frame().assign(high=[226.0, 222.49, 210.0])            # last row: high below close
    out, _ = validate_history(df, "OGDC", now=NOW)
    assert list(out["is_anomaly"]) == [True, False, False]          # sorted oldest first: 11-04 is the inconsistent one


def test_todays_row_is_dropped_before_the_close_and_kept_after():
    df = make_prices(5, last=date(2026, 11, 11))
    before = datetime(2026, 11, 11, 8, 0, tzinfo=timezone.utc)      # 13:00 Pakistan, session still open
    after = datetime(2026, 11, 11, 12, 30, tzinfo=timezone.utc)     # 17:30 Pakistan
    out, warnings = validate_history(df, "OGDC", now=before)
    assert out["date"].max() == date(2026, 11, 10) and "dropped the row dated 2026-11-11" in warnings[0]
    assert validate_history(df, "OGDC", now=after)[0]["date"].max() == date(2026, 11, 11)


def test_stale_symbol_is_reported():
    df = make_prices(5, last=date(2025, 1, 3))                       # like ENGRO: history stops long ago
    _, warnings = validate_history(df, "ENGRO", now=NOW)
    assert any("STALE" in w and "2025-01-03" in w for w in warnings)


def test_index_needs_only_date_and_close():
    df = pd.DataFrame({"date": ["2026-11-09", "2026-11-10"], "close": [150000.0, 151000.5]})
    out, _ = validate_history(df, "KSE100", "index", now=NOW)
    assert out["close"].tolist() == [150000.0, 151000.5] and out["volume"].isna().all()


# --- items ----------------------------------------------------------------------------------

def test_prices_to_items():
    df, _ = validate_history(raw_frame(), "OGDC", now=NOW)
    items = prices_to_items("ogdc", df, "psxdata", "https://example.invalid/OGDC")
    assert [it.id for it in items] == ["OGDC-PRICE-2026-11-04", "OGDC-PRICE-2026-11-05", "OGDC-PRICE-2026-11-06"]
    assert all(it.ticker == "OGDC" and it.kind == "price" and it.market == "PSX" for it in items)
    assert all(it.source == "psxdata" and it.source_url == "https://example.invalid/OGDC" for it in items)
    assert "anomaly" in items[0].text
    assert "vs previous close" not in items[0].text
    assert "-0.33% vs previous close 218.00" in items[1].text
    assert "close 221.19 PKR" in items[2].text and "9,560,957" in items[2].text and "not adjusted" in items[2].text
    assert items[2].value == 221.19


def test_items_for_a_window_use_the_earlier_close_and_never_later_rows():
    df, _ = validate_history(make_prices(10), "OGDC", now=NOW)
    window = prices_to_items("OGDC", df, "psxdata", None, start=date(2026, 11, 5), end=date(2026, 11, 9))
    assert [i.date for i in window] == [date(2026, 11, 5), date(2026, 11, 6), date(2026, 11, 9)]
    assert "vs previous close" in window[0].text            # the close before the window is earlier data
    assert max(i.date for i in window) <= date(2026, 11, 9)


def test_a_jump_beyond_the_limit_is_labelled_not_treated_as_a_return():
    df = make_prices(10, step=0.0)
    df.loc[9, ["open", "high", "low", "close"]] = [85.0, 85.5, 84.5, 85.0]
    clean, _ = validate_history(df, "LUCK", now=NOW)
    last = prices_to_items("LUCK", clean, "psxdata", None)[-1]
    assert "Suspected unadjusted corporate action" in last.text and "-15.00%" in last.text


# --- loader (copied cases) ----------------------------------------------------------------------

def loader(tmp_path, *results, live=True, name="fake"):
    src, t = FakeSource(name, *results), FakeTime()
    pl = PriceLoader(settings(tmp_path), src, live=live, throttle=Throttle(5, t.sleep, t.clock), now=lambda: NOW)
    return pl, src, t


def test_first_live_call_fetches_once_and_caches(tmp_path):
    pl, src, _ = loader(tmp_path, raw_frame())
    h = pl.load_history("ogdc")
    assert not h.from_cache and src.calls == ["OGDC"] and h.source == "fake" and h.source_url.endswith("/fake/OGDC")
    assert list(h.df["date"]) == sorted(h.df["date"])
    assert (tmp_path / "cache" / "prices" / "fake" / "OGDC.csv").exists()

    again = pl.load_history("OGDC")
    assert again.from_cache and src.calls == ["OGDC"]               # no second request
    pd.testing.assert_frame_equal(again.df, h.df, check_dtype=False)


def test_offline_reads_cache_and_never_fetches(tmp_path):
    loader(tmp_path, raw_frame())[0].load_history("OGDC")
    offline, src, _ = loader(tmp_path, live=False)
    assert offline.load_history("OGDC").from_cache and src.calls == []


def test_offline_without_cache_is_a_cache_miss(tmp_path):
    with pytest.raises(CacheMiss, match="--live"):
        loader(tmp_path, live=False)[0].load_history("OGDC")


def test_refresh_needs_live(tmp_path):
    loader(tmp_path, raw_frame())[0].load_history("OGDC")
    with pytest.raises(LiveFetchDisabled):
        loader(tmp_path, live=False)[0].load_history("OGDC", refresh=True)


def test_refresh_refetches_and_updates_cache(tmp_path):
    pl, src, _ = loader(tmp_path, make_prices(5), make_prices(6))
    pl.load_history("OGDC")
    assert len(pl.load_history("OGDC", refresh=True).df) == 6 and src.calls == ["OGDC", "OGDC"]


def test_refresh_with_fewer_rows_is_rejected_and_cache_kept(tmp_path):
    pl, _, _ = loader(tmp_path, make_prices(6), make_prices(3))
    pl.load_history("OGDC")
    with pytest.raises(StructureChangedError, match="fewer"):
        pl.load_history("OGDC", refresh=True)
    assert len(pl.load_history("OGDC").df) == 6


def test_live_calls_are_spaced_by_the_throttle(tmp_path):
    pl, _, t = loader(tmp_path, make_prices(5), make_prices(5))
    pl.load_history("OGDC")
    pl.load_history("HBL")
    assert t.sleeps == [5]


def test_cache_lacking_needed_days_is_refetched_only_when_old(tmp_path):
    pl, src, _ = loader(tmp_path, make_prices(5, last=date(2026, 11, 6)), make_prices(8, last=date(2026, 11, 10)))
    pl.load_history("OGDC")                                              # fetched "now"
    assert pl.load_history("OGDC", needed_until=date(2026, 11, 10)).df["date"].max() == date(2026, 11, 6)   # fresh: no request
    assert src.calls == ["OGDC"]
    later = PriceLoader(settings(tmp_path), src, live=True, throttle=Throttle(0), now=lambda: datetime(2026, 11, 13, 12, 0, tzinfo=timezone.utc))
    assert later.load_history("OGDC", needed_until=date(2026, 11, 12)).df["date"].max() == date(2026, 11, 10)
    assert src.calls == ["OGDC", "OGDC"]


@pytest.mark.parametrize("bad, match", [
    (make_prices(5).iloc[0:0], "no price rows"),
    (make_prices(5).drop(columns=["close"]), "missing columns"),
    (pd.concat([make_prices(5), make_prices(5).iloc[[0]].assign(close=1.0)]), "different values"),
    (make_prices(5, last=date(2026, 11, 20)), "implausible date range"),
])
def test_bad_source_output_is_rejected_and_not_cached(tmp_path, bad, match):
    pl, _, _ = loader(tmp_path, bad)
    with pytest.raises(StructureChangedError, match=match):
        pl.load_history("OGDC")
    assert not (tmp_path / "cache" / "prices" / "fake" / "OGDC.csv").exists()


def test_cache_round_trips_dates_volume_and_anomaly(tmp_path):
    df, _ = validate_history(raw_frame(), "OGDC", now=NOW)
    PriceCache(tmp_path, "fake").put("OGDC", df, {"fetched_utc": "2026-11-11T12:00:00+00:00"})
    back, _ = PriceCache(tmp_path, "fake").get("OGDC")
    assert back["date"].tolist() == df["date"].tolist() and back["is_anomaly"].tolist() == [True, False, False]


def test_slice_prices():
    df, _ = validate_history(make_prices(10), "OGDC", now=NOW)
    assert slice_prices(df, date(2026, 11, 5), date(2026, 11, 6))["date"].tolist() == [date(2026, 11, 5), date(2026, 11, 6)]


# --- fallback policy ---------------------------------------------------------------------------------

def service(tmp_path, primary_results, fallback_results, live=True):
    t = FakeTime()
    thr = Throttle(0, t.sleep, t.clock)
    p, f = FakeSource("primary", *primary_results), FakeSource("fallback", *fallback_results)
    st = settings(tmp_path)
    return PriceService(PriceLoader(st, p, live, thr, now=lambda: NOW), PriceLoader(st, f, live, thr, now=lambda: NOW)), p, f


@pytest.mark.parametrize("error", [ServerError("503 after retries"), StructureChangedError("table gone")])
def test_fallback_is_used_when_the_primary_fails(tmp_path, error):
    svc, p, f = service(tmp_path, [error], [make_prices(6)])
    h = svc.load_history("OGDC")
    assert p.calls == ["OGDC"] and f.calls == ["OGDC"]
    assert h.source == "fallback"                                       # items will be stamped with the source that supplied them
    assert any("primary source primary failed" in w for w in h.warnings)


def test_a_refusal_is_never_answered_by_the_other_source(tmp_path):
    svc, p, f = service(tmp_path, [BlockedError("HTTP 403")], [make_prices(6)])
    with pytest.raises(BlockedError):
        svc.load_history("OGDC")
    assert p.calls == ["OGDC"] and f.calls == []                       # the fallback's fetch is never called


def test_a_refusal_by_the_fallback_also_stops(tmp_path):
    svc, _, f = service(tmp_path, [ServerError("down")], [BlockedError("HTTP 429")])
    with pytest.raises(BlockedError):
        svc.load_history("OGDC")


def test_offline_the_fallbacks_cache_is_read_but_never_fetched(tmp_path):
    svc_live, _, _ = service(tmp_path, [ServerError("down")], [make_prices(6)])
    svc_live.load_history("OGDC")                                       # fills the fallback's cache
    offline, p, f = service(tmp_path, [make_prices(5)], [make_prices(5)], live=False)
    h = offline.load_history("OGDC")
    assert h.source == "fallback" and h.from_cache and p.calls == [] and f.calls == []


def test_both_sources_failing_reports_both(tmp_path):
    svc, _, _ = service(tmp_path, [ServerError("a down")], [StructureChangedError("b changed")])
    with pytest.raises(ServerError, match="a down.*fallback fallback: StructureChangedError"):
        svc.load_history("OGDC")
