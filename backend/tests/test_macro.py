"""Macro context: the as-of rule for overseas series (one-day lag), partial failure, optional sources, cache-only."""

import json
from datetime import date

import pandas as pd
import pytest
from pydantic import SecretStr

from app.data.fetch.errors import BlockedError, ServerError
from app.data.quant.calendar import TradingCalendar, next_weekday_after
from app.data.quant.macro import (
    FRED_SERIES,
    USDPKR,
    YF_SERIES,
    MacroLoader,
    index_items,
    item_date,
    observations_to_items,
    parse_fred,
    parse_frankfurter,
)
from app.schemas import MACRO, EvidenceBundle
from tests.quant_helpers import NOW, settings

FRI, MON, TUE = date(2026, 11, 6), date(2026, 11, 9), date(2026, 11, 10)
DAYS = [d.date() for d in pd.bdate_range("2026-10-01", "2026-11-30")]
CAL = TradingCalendar(DAYS)
CAL_MON_HOLIDAY = TradingCalendar([d for d in DAYS if d != MON])
VIX = next(s for s in FRED_SERIES if s.key == "VIX")
BRENT = next(s for s in FRED_SERIES if s.key == "BRENT")
BROAD = next(s for s in FRED_SERIES if s.key == "USD_BROAD")


# --- the one-day lag -----------------------------------------------------------------------------

def test_a_us_value_for_day_d_is_dated_the_next_psx_trading_day(tmp_path):
    s = settings(tmp_path)
    assert item_date(VIX, date(2026, 11, 4), CAL, s) == date(2026, 11, 5)      # Wednesday -> Thursday
    assert item_date(VIX, FRI, CAL, s) == MON                                  # Friday -> Monday
    assert item_date(VIX, date(2026, 11, 7), CAL, s) == MON                    # a Saturday value -> Monday


def test_a_psx_holiday_pushes_the_item_to_the_following_session(tmp_path):
    assert item_date(VIX, FRI, CAL_MON_HOLIDAY, settings(tmp_path)) == TUE


def test_calendar_without_data_falls_back_to_the_next_weekday():
    assert TradingCalendar().next_trading_day_after(FRI) == MON
    assert next_weekday_after(date(2026, 11, 7)) == MON
    assert TradingCalendar([FRI]).next_trading_day_after(FRI) == MON           # past the last known day


def test_the_value_is_not_visible_on_its_own_day(tmp_path):
    items = observations_to_items(VIX, [(FRI, 18.5)], CAL, settings(tmp_path))
    assert items[0].date == MON and items[0].id == "MACRO-VIX-2026-11-06" and items[0].value == 18.5
    assert "2026-11-06" in items[0].text and "2026-11-09" in items[0].text and "FRED" in items[0].text
    visible = [i for i in items if i.date <= FRI]                              # as_of Friday
    assert visible == []
    with pytest.raises(ValueError, match="look-ahead"):
        EvidenceBundle(ticker="OGDC", as_of=FRI, items=tuple(items))           # the bundle itself refuses it
    assert EvidenceBundle(ticker="OGDC", as_of=MON, items=tuple(items)).ids() == {items[0].id}


def test_weekly_release_series_wait_longer(tmp_path):
    s = settings(tmp_path)
    assert item_date(BROAD, FRI, CAL, s) == date(2026, 11, 16)                 # Friday + 7 days = Friday -> Monday 16th
    assert item_date(BRENT, FRI, CAL, s) == date(2026, 11, 16)                 # + 9 days = Sunday 15th -> Monday 16th
    assert item_date(BRENT, FRI, CAL, s) > item_date(VIX, FRI, CAL, s)


def test_sbp_usdpkr_lag_is_a_setting(tmp_path):
    assert item_date(USDPKR, FRI, CAL, settings(tmp_path)) == MON                                   # default: 1 trading day
    assert item_date(USDPKR, FRI, CAL, settings(tmp_path, usdpkr_lag_trading_days=2)) == TUE
    assert item_date(USDPKR, FRI, CAL, settings(tmp_path, usdpkr_lag_trading_days=0)) == FRI


def test_window_filters_by_item_date_not_observation_date(tmp_path):
    items = observations_to_items(VIX, [(FRI, 1.0), (date(2026, 11, 9), 2.0)], CAL, settings(tmp_path), start=MON, end=MON)
    assert [i.id for i in items] == ["MACRO-VIX-2026-11-06"]                   # Friday's value is dated Monday, Monday's is Tuesday


def test_psx_index_items_are_dated_the_same_day():
    df = pd.DataFrame({"date": [FRI, MON], "close": [150000.0, 151500.0]})
    items = index_items("KSE100", "KSE-100 Index", df, "psxdata", "https://example.invalid", FRI, MON)
    assert [i.date for i in items] == [FRI, MON] and all(i.ticker == MACRO and i.kind == "macro" for i in items)
    assert "+1.00% vs previous close 150,000.00" in items[1].text


# --- parsers -------------------------------------------------------------------------------------

def test_parse_frankfurter_array_and_identity_rows():
    text = json.dumps([{"date": "2026-11-06", "base": "USD", "quote": "PKR", "rate": 280.1},
                       {"date": "2026-11-06", "base": "USD", "quote": "USD", "rate": 1}])
    assert parse_frankfurter(text) == [(FRI, 280.1)]


@pytest.mark.parametrize("text", ["not json", '{"a": 1}', "[]", '[{"date": "2026-11-06"}]'])
def test_parse_frankfurter_rejects_changed_answers(text):
    with pytest.raises(Exception, match="Frankfurter"):
        parse_frankfurter(text)


def test_parse_fred_skips_missing_values():
    text = json.dumps({"observations": [{"date": "2026-11-05", "value": "."}, {"date": "2026-11-06", "value": "18.5"}]})
    assert parse_fred(text) == [(FRI, 18.5)]
    with pytest.raises(Exception, match="FRED"):
        parse_fred('{"error_code": 400}')


# --- loader: every source optional ---------------------------------------------------------------

FRANKFURTER = json.dumps([{"date": "2026-11-06", "base": "USD", "quote": "PKR", "rate": 280.25},
                          {"date": "2026-11-09", "base": "USD", "quote": "PKR", "rate": 280.5}])
FRED_TEXT = json.dumps({"observations": [{"date": "2026-11-06", "value": "4.1"}]})


class FakeClient:
    def __init__(self, fail=()):
        self.fail, self.calls = set(fail), []

    def get_text(self, url, headers=None, params=None):
        key = "frankfurter" if "frankfurter" in url else params["series_id"]
        self.calls.append((url, dict(params or {})))
        if key in self.fail:
            raise self.fail_with if hasattr(self, "fail_with") else ServerError(f"{key} is down")
        return FRANKFURTER if key == "frankfurter" else FRED_TEXT


def loader(tmp_path, client, live=True, yf=None, **kw):
    return MacroLoader(settings(tmp_path, **kw), client, CAL, tmp_path / "cache", live=live, yfinance_fetch=yf, now=lambda: NOW)


def test_usdpkr_works_and_everything_else_says_why_it_is_unavailable(tmp_path):
    res = loader(tmp_path, FakeClient()).load(date(2026, 11, 1), date(2026, 11, 30))
    assert {i.id for i in res.items} == {"MACRO-USDPKR-2026-11-06", "MACRO-USDPKR-2026-11-09"}
    assert [i.date for i in res.items] == [MON, TUE]
    un = res.unavailable()
    assert set(un) == {"BRENT", "VIX", "USD_BROAD", "US10Y", "EEM", "FM"}
    assert "FRED_ENABLED=false" in un["VIX"] and "caching" in un["VIX"] and "YFINANCE_ENABLED=false" in un["EEM"]


def test_fred_needs_both_the_switch_and_the_key(tmp_path):
    res = loader(tmp_path, FakeClient(), fred_enabled=True).load(date(2026, 11, 1), date(2026, 11, 30))
    assert res.unavailable()["VIX"] == "FRED_API_KEY is not set"


def test_fred_series_load_when_enabled_and_the_key_is_not_stored_anywhere(tmp_path):
    client = FakeClient()
    res = loader(tmp_path, client, fred_enabled=True, fred_api_key=SecretStr("k" * 32)).load(date(2026, 11, 1), date(2026, 11, 30))
    vix = [i for i in res.items if i.id.startswith("MACRO-VIX")]
    assert vix and vix[0].date == MON and res.availability["VIX"].available
    assert any(p.get("api_key") == "k" * 32 for _, p in client.calls)          # sent to FRED ...
    stored = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "cache").rglob("*") if p.is_file())
    dumped = "".join(i.model_dump_json() for i in res.items)
    assert "k" * 32 not in stored and "k" * 32 not in dumped                   # ... and never written to the cache or items


def test_one_source_down_does_not_stop_the_others(tmp_path):
    client = FakeClient(fail={"VIXCLS"})
    res = loader(tmp_path, client, fred_enabled=True, fred_api_key=SecretStr("k" * 32)).load(date(2026, 11, 1), date(2026, 11, 30))
    assert not res.availability["VIX"].available and "ServerError" in res.availability["VIX"].message
    assert res.availability["US10Y"].available and res.availability["USDPKR"].available
    assert {i.id.split("-")[1] for i in res.items} == {"USDPKR", "BRENT", "USD_BROAD", "US10Y"}


def test_a_refusal_from_a_macro_api_marks_that_series_unavailable_only(tmp_path):
    client = FakeClient(fail={"frankfurter"})
    client.fail_with = BlockedError("HTTP 429 from api.frankfurter.dev")
    res = loader(tmp_path, client, fred_enabled=True, fred_api_key=SecretStr("k" * 32)).load(date(2026, 11, 1), date(2026, 11, 30))
    assert "BlockedError" in res.availability["USDPKR"].message and res.availability["VIX"].available


def test_yfinance_is_optional_and_allowed_to_fail(tmp_path):
    def yf(symbol, start, end):
        if symbol == "FM":
            raise RuntimeError("yahoo said no")
        return [(FRI, 55.5)]

    res = loader(tmp_path, FakeClient(), yf=yf, yfinance_enabled=True).load(date(2026, 11, 1), date(2026, 11, 30))
    assert res.availability["EEM"].available and not res.availability["FM"].available
    assert "yahoo said no" in res.availability["FM"].message
    eem = [i for i in res.items if "EEM" in i.id][0]
    assert eem.date == MON and eem.ticker == MACRO


def test_cache_only_reads_the_cache_and_never_calls_the_network(tmp_path):
    client = FakeClient()
    loader(tmp_path, client).load(date(2026, 11, 1), date(2026, 11, 30))       # fills the cache
    assert len(client.calls) == 1
    offline_client = FakeClient()
    res = loader(tmp_path, offline_client, live=False).load(date(2026, 11, 1), date(2026, 11, 30))
    assert offline_client.calls == [] and res.availability["USDPKR"].available and len(res.items) == 2


def test_cache_only_with_an_empty_cache_says_what_is_missing(tmp_path):
    res = loader(tmp_path, FakeClient(), live=False).load(date(2026, 11, 1), date(2026, 11, 30))
    assert res.items == [] and "nothing cached" in res.availability["USDPKR"].message


def test_series_tables_are_complete():
    assert {s.code for s in FRED_SERIES} == {"DCOILBRENTEU", "VIXCLS", "DTWEXBGS", "DGS10"}
    assert {s.code for s in YF_SERIES} == {"EEM", "FM"}


def test_a_series_that_stopped_updating_is_reported_as_stale(tmp_path):
    res = loader(tmp_path, FakeClient()).load(date(2026, 11, 1), date(2026, 11, 30))      # newest rate is 2026-11-09
    assert res.availability["USDPKR"].available and "STALE" in res.availability["USDPKR"].message
    fresh = loader(tmp_path / "b", FakeClient()).load(date(2026, 11, 1), date(2026, 11, 12))
    assert "STALE" not in fresh.availability["USDPKR"].message
