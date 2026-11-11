"""Macro context: the as-of rules of every series, parsers, partial failure, optional sources, cache-only, age fields."""

import json
from datetime import date

import pandas as pd
import pytest

from app.data.fetch.errors import BlockedError, NotFoundError, ServerError
from app.data.quant.calendar import TradingCalendar, next_weekday_after
from app.data.quant.macro import (
    BRENT,
    SKIPPED,
    US10Y,
    USD_BROAD,
    USDPKR,
    YF_SERIES,
    MacroLoader,
    index_items,
    item_date,
    next_monday_after,
    observation_date,
    observations_to_csv,
    observations_to_items,
    parse_eia_xls,
    parse_fed_h10,
    parse_frankfurter,
    parse_observations_csv,
    parse_treasury_csv,
)
from app.schemas import MACRO, EvidenceBundle
from tests.quant_helpers import FIXTURES, NOW, settings

FRI, MON, TUE = date(2026, 11, 6), date(2026, 11, 9), date(2026, 11, 10)
DAYS = [d.date() for d in pd.bdate_range("2026-10-01", "2026-11-30")]
CAL = TradingCalendar(DAYS)
CAL_MON_HOLIDAY = TradingCalendar([d for d in DAYS if d != MON])


# --- the as-of rules ------------------------------------------------------------------------------

def test_a_us_value_for_day_d_is_dated_the_next_psx_trading_day(tmp_path):
    s = settings(tmp_path)
    assert item_date(US10Y, date(2026, 11, 4), CAL, s) == date(2026, 11, 5)      # Wednesday -> Thursday
    assert item_date(US10Y, FRI, CAL, s) == MON                                  # Friday -> Monday
    assert item_date(US10Y, date(2026, 11, 7), CAL, s) == MON                    # a Saturday value -> Monday


def test_a_psx_holiday_pushes_the_item_to_the_following_session(tmp_path):
    assert item_date(US10Y, FRI, CAL_MON_HOLIDAY, settings(tmp_path)) == TUE


def test_calendar_without_data_falls_back_to_the_next_weekday():
    assert TradingCalendar().next_trading_day_after(FRI) == MON
    assert next_weekday_after(date(2026, 11, 7)) == MON
    assert TradingCalendar([FRI]).next_trading_day_after(FRI) == MON           # past the last known day


def test_the_value_is_not_visible_on_its_own_day(tmp_path):
    items = observations_to_items(US10Y, [(FRI, 4.86)], CAL, settings(tmp_path))
    assert items[0].date == MON and items[0].id == "MACRO-US10Y-2026-11-06" and items[0].value == 4.86
    assert "2026-11-06" in items[0].text and "2026-11-09" in items[0].text and "US Treasury" in items[0].text
    assert [i for i in items if i.date <= FRI] == []                           # as_of Friday: nothing
    with pytest.raises(ValueError, match="look-ahead"):
        EvidenceBundle(ticker="OGDC", as_of=FRI, items=tuple(items))           # the bundle itself refuses it
    assert EvidenceBundle(ticker="OGDC", as_of=MON, items=tuple(items)).ids() == {items[0].id}


def test_eia_brent_waits_nine_days_for_its_release(tmp_path):
    s = settings(tmp_path)
    assert item_date(BRENT, FRI, CAL, s) == date(2026, 11, 16)                 # Friday + 9 days = Sunday 15th -> Monday 16th
    assert item_date(BRENT, FRI, CAL, s) > item_date(US10Y, FRI, CAL, s)


def test_fed_broad_dollar_waits_for_the_monday_release_plus_one_day(tmp_path):
    s = settings(tmp_path)
    assert next_monday_after(FRI) == MON and next_monday_after(MON) == date(2026, 11, 16) and next_monday_after(date(2026, 11, 8)) == MON
    # Friday 6th -> released Monday 9th 16:15 US time -> first session that may use it: Tuesday 10th (Monday + 1 day allowance -> next trading day after Tuesday is Wednesday)
    assert item_date(USD_BROAD, FRI, CAL, s) == date(2026, 11, 11)
    assert item_date(USD_BROAD, MON, CAL, s) == date(2026, 11, 18)             # Monday's own value comes out the following Monday
    assert item_date(USD_BROAD, FRI, CAL, s) > item_date(US10Y, FRI, CAL, s)


def test_sbp_usdpkr_lag_is_a_setting(tmp_path):
    assert item_date(USDPKR, FRI, CAL, settings(tmp_path)) == MON                                   # default: 1 trading day
    assert item_date(USDPKR, FRI, CAL, settings(tmp_path, usdpkr_lag_trading_days=2)) == TUE
    assert item_date(USDPKR, FRI, CAL, settings(tmp_path, usdpkr_lag_trading_days=0)) == FRI


def test_window_filters_by_item_date_not_observation_date(tmp_path):
    items = observations_to_items(US10Y, [(FRI, 1.0), (date(2026, 11, 9), 2.0)], CAL, settings(tmp_path), start=MON, end=MON)
    assert [i.id for i in items] == ["MACRO-US10Y-2026-11-06"]                 # Friday's value is dated Monday, Monday's is Tuesday


def test_every_item_carries_its_age_at_the_item_date(tmp_path):
    items = observations_to_items(USDPKR, [(FRI, 280.25)], CAL, settings(tmp_path))
    assert items[0].values == {"age_days_at_item_date": 3.0} and "age at that date: 3 calendar days" in items[0].text
    assert observation_date(items[0].id) == FRI


def test_psx_index_items_are_dated_the_same_day():
    df = pd.DataFrame({"date": [FRI, MON], "close": [150000.0, 151500.0]})
    items = index_items("KSE100", "KSE-100 Index", df, "psxdata", "https://example.invalid", FRI, MON)
    assert [i.date for i in items] == [FRI, MON] and all(i.ticker == MACRO and i.kind == "macro" for i in items)
    assert "+1.00% vs previous close 150,000.00" in items[1].text


# --- parsers -------------------------------------------------------------------------------------

FRANKFURTER = (FIXTURES / "frankfurter_sbp_sample.json").read_text(encoding="utf-8")
TREASURY = (FIXTURES / "treasury_par_yield_sample.csv").read_text(encoding="utf-8")
FED = (FIXTURES / "fed_h10_broad_dollar_sample.html").read_text(encoding="utf-8")
EIA = (FIXTURES / "eia_brent_sample.xls").read_bytes()


def test_parse_frankfurter_array_and_identity_rows():
    assert parse_frankfurter(FRANKFURTER) == [(FRI, 280.25), (MON, 280.5)]          # the USD/USD identity row is ignored


@pytest.mark.parametrize("text", ["not json", '{"a": 1}', "[]", '[{"date": "2026-11-06"}]'])
def test_parse_frankfurter_rejects_changed_answers(text):
    with pytest.raises(Exception, match="Frankfurter"):
        parse_frankfurter(text)


def test_parse_treasury_takes_the_ten_year_column_and_skips_na():
    assert parse_treasury_csv(TREASURY) == [(MON, 4.88), (FRI, 4.86), (date(2026, 11, 4), 4.84)]     # 11/05 is N/A


@pytest.mark.parametrize("text", ["", "Date,1 Mo\n11/09/2026,4.1\n", "Date,10 Yr\nnot a date,abc\n"])
def test_parse_treasury_rejects_changed_files(text):
    with pytest.raises(Exception, match="Treasury"):
        parse_treasury_csv(text)


def test_parse_fed_skips_nd_and_reads_two_digit_years():
    assert parse_fed_h10(FED) == [(date(2026, 11, 2), 120.5), (date(2026, 11, 3), 120.75), (date(2026, 11, 5), 121.1), (FRI, 121.8803)]
    assert parse_fed_h10("<table><tr><td>2-JAN-06</td><td>101.4155</td></tr></table>") == [(date(2006, 1, 2), 101.4155)]
    with pytest.raises(Exception, match="Fed H.10"):
        parse_fed_h10("<html>moved</html>")


def test_parse_eia_workbook_reads_dates_and_skips_blank_values():
    assert parse_eia_xls(EIA) == [(date(2026, 11, 2), 80.5), (date(2026, 11, 3), 81.25), (date(2026, 11, 5), 79.0)]
    with pytest.raises(Exception, match="EIA"):
        parse_eia_xls(b"this is not a workbook")


def test_normalised_observations_round_trip():
    obs = [(date(2026, 11, 2), 80.5), (date(2026, 11, 3), 81.25)]
    assert parse_observations_csv(observations_to_csv(obs)) == obs


# --- loader: every source optional ---------------------------------------------------------------

class FakeClient:
    """Answers every source the loader asks for; `fail` names sources that raise, `fail_with` the error."""

    def __init__(self, fail=(), fail_with=None):
        self.fail, self.fail_with, self.calls = set(fail), fail_with, []

    def _key(self, url):
        return next(k for k in ("frankfurter", "treasury", "eia", "federalreserve") if k in url)

    def _maybe_fail(self, key):
        if key in self.fail:
            raise self.fail_with or ServerError(f"{key} is down")

    def get_text(self, url, headers=None, params=None):
        key = self._key(url)
        self.calls.append(url)
        self._maybe_fail(key)
        return {"frankfurter": FRANKFURTER, "treasury": TREASURY, "federalreserve": FED}[key]

    def get_bytes(self, url, headers=None):
        self.calls.append(url)
        self._maybe_fail("eia")
        return EIA


def loader(tmp_path, client, live=True, yf=None, **kw):
    return MacroLoader(settings(tmp_path, **kw), client, CAL, tmp_path / "cache", live=live, yfinance_fetch=yf, now=lambda: NOW)


WINDOW = (date(2026, 11, 1), date(2026, 11, 30))


def test_all_four_sources_load_and_the_rest_say_why_they_are_unavailable(tmp_path):
    res = loader(tmp_path, FakeClient()).load(*WINDOW)
    assert {i.id.split("-")[1] for i in res.items} == {"USDPKR", "US10Y", "BRENT", "USD_BROAD"}
    un = res.unavailable()
    assert set(un) == {"VIX", "EEM", "FM"}
    assert "forbid storing" in un["VIX"] and "YFINANCE_ENABLED=false" in un["EEM"]
    assert all(res.availability[k].available for k in ("USDPKR", "US10Y", "BRENT", "USD_BROAD"))
    assert "VIX" in SKIPPED


def test_item_dates_follow_each_sources_rule(tmp_path):
    res = loader(tmp_path, FakeClient()).load(*WINDOW)
    by_id = {i.id: i for i in res.items}
    assert by_id["MACRO-US10Y-2026-11-06"].date == MON
    assert by_id["MACRO-USDPKR-2026-11-06"].date == MON
    assert by_id["MACRO-USD_BROAD-2026-11-06"].date == date(2026, 11, 11)
    assert by_id["MACRO-BRENT-2026-11-03"].date == date(2026, 11, 13)           # + 9 days = Thursday 12th -> Friday 13th


def test_treasury_asks_for_each_calendar_year_in_the_range(tmp_path):
    client = FakeClient()
    loader(tmp_path, client).load(date(2026, 1, 15), date(2026, 11, 30))       # fetch_from is 30 days earlier: Dec 2025
    urls = [u for u in client.calls if "treasury" in u]
    assert len(urls) == 2 and "/2025/all" in urls[0] and "/2026/all" in urls[1]


def test_one_source_down_does_not_stop_the_others(tmp_path):
    res = loader(tmp_path, FakeClient(fail={"treasury"})).load(*WINDOW)
    assert not res.availability["US10Y"].available and "ServerError" in res.availability["US10Y"].message
    assert all(res.availability[k].available for k in ("USDPKR", "BRENT", "USD_BROAD"))
    assert {i.id.split("-")[1] for i in res.items} == {"USDPKR", "BRENT", "USD_BROAD"}


def test_a_refusal_marks_that_series_unavailable_only(tmp_path):
    client = FakeClient(fail={"eia"}, fail_with=BlockedError("HTTP 403 from www.eia.gov"))
    res = loader(tmp_path, client).load(*WINDOW)
    assert "BlockedError" in res.availability["BRENT"].message
    assert res.availability["US10Y"].available and res.availability["USD_BROAD"].available and res.availability["USDPKR"].available


def test_a_changed_page_marks_that_series_unavailable_only(tmp_path):
    class Moved(FakeClient):
        def get_text(self, url, headers=None, params=None):
            return "<html>moved</html>" if "federalreserve" in url else super().get_text(url, headers, params)

    res = loader(tmp_path, Moved()).load(*WINDOW)
    assert "StructureChangedError" in res.availability["USD_BROAD"].message and res.availability["BRENT"].available


def test_fred_switch_is_kept_but_does_nothing(tmp_path):
    client = FakeClient()
    res = loader(tmp_path, client, fred_enabled=True).load(*WINDOW)
    assert "no effect" in res.availability["FRED"].message
    assert not any("stlouisfed" in u for u in client.calls)                    # no FRED request exists any more


def test_yfinance_is_optional_and_allowed_to_fail(tmp_path):
    def yf(symbol, start, end):
        if symbol == "FM":
            raise RuntimeError("yahoo said no")
        return [(FRI, 55.5)]

    res = loader(tmp_path, FakeClient(), yf=yf, yfinance_enabled=True).load(*WINDOW)
    assert res.availability["EEM"].available and not res.availability["FM"].available
    assert "yahoo said no" in res.availability["FM"].message
    eem = [i for i in res.items if "EEM" in i.id][0]
    assert eem.date == MON and eem.ticker == MACRO


def test_cache_only_reads_the_cache_and_never_calls_the_network(tmp_path):
    client = FakeClient()
    first = loader(tmp_path, client).load(*WINDOW)                             # fills the cache
    assert len(client.calls) == 4
    offline = FakeClient()
    res = loader(tmp_path, offline, live=False).load(*WINDOW)
    assert offline.calls == []
    assert [i.model_dump() for i in res.items] == [i.model_dump() for i in first.items]   # identical items from the cache alone


def test_cache_only_with_an_empty_cache_says_what_is_missing(tmp_path):
    res = loader(tmp_path, FakeClient(), live=False).load(*WINDOW)
    assert res.items == [] and all("nothing cached" in res.availability[k].message for k in ("USDPKR", "US10Y", "BRENT", "USD_BROAD"))


def test_a_failed_refresh_falls_back_to_the_cached_copy_with_a_warning(tmp_path):
    loader(tmp_path, FakeClient()).load(*WINDOW)
    later = loader(tmp_path, FakeClient(fail={"federalreserve"}), live=True)
    later._now = lambda: NOW.replace(day=20)                                   # the cached copy is older than FETCH_MAX_AGE_HOURS
    res = later.load(*WINDOW)
    assert res.availability["USD_BROAD"].available and "using cached copy" in res.availability["USD_BROAD"].message


def test_series_tables_are_complete():
    assert {s.code for s in YF_SERIES} == {"EEM", "FM"}
    assert {US10Y.key, BRENT.key, USD_BROAD.key} == {"US10Y", "BRENT", "USD_BROAD"}


def test_a_series_that_stopped_updating_is_reported_as_stale(tmp_path):
    res = loader(tmp_path, FakeClient()).load(*WINDOW)                         # newest rate is 2026-11-09, window ends 30 Nov
    assert res.availability["USDPKR"].available and "STALE" in res.availability["USDPKR"].message
    fresh = loader(tmp_path / "b", FakeClient()).load(date(2026, 11, 1), date(2026, 11, 12))
    assert "STALE" not in fresh.availability["USDPKR"].message


def test_not_found_is_reported_not_raised(tmp_path):
    res = loader(tmp_path, FakeClient(fail={"treasury"}, fail_with=NotFoundError("HTTP 404"))).load(*WINDOW)
    assert "NotFoundError" in res.availability["US10Y"].message
    json.dumps(res.unavailable())                                              # plain strings, safe for the manifest
