"""scripts/update_prices.py with fakes only: a fake PSX, a fake evidence.prices and a throttle that never sleeps. No network, no database."""
import importlib.util
import io
import json
import re
import socket
import sys
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from mizan.data.evidence_db import EvidenceDbError
from mizan.fetcher.client import Throttle
from mizan.fetcher.errors import BlockedError, ServerError

SCRIPT = __import__("pathlib").Path(__file__).resolve().parents[1] / "scripts" / "update_prices.py"
spec = importlib.util.spec_from_file_location("update_prices", SCRIPT)
up = importlib.util.module_from_spec(spec)
sys.modules["update_prices"] = up          # dataclasses look their module up while the file runs
spec.loader.exec_module(up)

EVENING = datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)      # 19:00 PKT: today's row is final
MORNING = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)       # 11:00 PKT: market open, today's row is intraday


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("these tests must not open a connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)


def history(first: str, last: str, close=lambda d: 100.0) -> pd.DataFrame:
    """Business days first..last, newest first like psxdata."""
    days = list(pd.bdate_range(first, last))[::-1]
    return pd.DataFrame({"date": days, "open": [close(d) for d in days], "high": [close(d) + 1 for d in days],
                         "low": [close(d) - 1 for d in days], "close": [close(d) for d in days],
                         "volume": pd.array([1000] * len(days), dtype="Int64"), "is_anomaly": [False] * len(days)})


def stored_rows(first: str, last: str, close=lambda d: 100.0) -> dict:
    return {d.date(): (close(d), close(d) + 1, close(d) - 1, close(d), 1000, False) for d in pd.bdate_range(first, last)}


class FakeTable:
    """evidence.prices in memory with the real table's rules: primary key (ticker, date), insert-or-nothing, newest date re-checked."""

    def __init__(self, rows: dict | None = None):
        self.rows = {t: dict(r) for t, r in (rows or {}).items()}
        self.appends: list[tuple[str, int]] = []

    def read(self, ticker):
        return dict(self.rows.get(ticker, {}))

    def append(self, ticker, rows, after, fetched_at):
        current = self.rows.setdefault(ticker, {})
        if (max(current) if current else None) != after:
            raise EvidenceDbError("changed")
        n = 0
        for d, row in rows:
            if d not in current:                    # ON CONFLICT DO NOTHING
                current[d] = row
                n += 1
        self.appends.append((ticker, n))
        return n

    def stats(self):
        n = sum(len(r) for r in self.rows.values())
        return n, n * 137


class FakePsx:
    def __init__(self, histories: dict):
        self.histories, self.calls = histories, []

    def __call__(self, ticker):
        self.calls.append(ticker)
        h = self.histories[ticker]
        if isinstance(h, Exception):
            raise h
        return h.copy()


def no_sleep_throttle():
    return Throttle(5.0, sleep=lambda s: None)


def run(argv, table, psx, now=EVENING, tmp_path=None, **kw):
    out = io.StringIO()
    code = up.main(argv, table=table, fetch=psx, throttle=no_sleep_throttle(), now=lambda: now,
                   list_path=(tmp_path / "kse100.json") if tmp_path else up.LIST_PATH, out=out, **kw)
    return code, out.getvalue()


# --- the KSE-100 list -------------------------------------------------------------------

def test_xd_marker_is_removed():
    assert up.strip_marker("SNGPXD") == "SNGP"
    assert up.strip_marker("thcclxd ") == "THCCL"
    assert up.strip_marker("OGDC") == "OGDC"
    assert up.strip_marker("XD") == "XD"


def test_a_listed_symbol_that_ends_in_xd_is_kept():
    assert up.strip_marker("ABCXD", known={"ABCXD", "OGDC"}) == "ABCXD"
    assert up.strip_marker("SNGPXD", known={"SNGP"}) == "SNGP"


def raw_index(n=100):
    syms = [f"S{i:03d}" for i in range(n - 2)] + ["SNGPXD", "THCCLXD"]
    return syms, set(syms[:-2]) | {"SNGP", "THCCL"}


def test_list_is_fetched_once_stored_with_its_date_and_markers_removed(tmp_path):
    syms, known = raw_index()
    calls = []
    kw = dict(fetch_index=lambda: calls.append("index") or syms, fetch_symbols=lambda: calls.append("symbols") or known)
    code, out = run(["--list-only"], FakeTable(), FakePsx({}), tmp_path=tmp_path, **kw)
    assert code == 0
    saved = json.loads((tmp_path / "kse100.json").read_text())
    assert saved["count"] == 100 and "SNGP" in saved["symbols"] and "SNGPXD" not in saved["symbols"]
    assert saved["shown_as"] == {"SNGP": "SNGPXD", "THCCL": "THCCLXD"}
    assert saved["fetched_utc"].startswith("2026-12-08T14:00")
    assert "SNGP" in out
    run(["--list-only"], FakeTable(), FakePsx({}), tmp_path=tmp_path, **kw)
    assert calls == ["index", "symbols"]                       # the stored list is reused, not fetched again


def test_refresh_list_fetches_again_and_reports_changes(tmp_path):
    syms, known = raw_index()
    run(["--list-only"], FakeTable(), FakePsx({}), tmp_path=tmp_path, fetch_index=lambda: syms, fetch_symbols=lambda: known)
    new = [s for s in syms if s != "S000"] + ["NEWCO"]
    code, out = run(["--list-only", "--refresh-list"], FakeTable(), FakePsx({}), tmp_path=tmp_path,
                    fetch_index=lambda: new, fetch_symbols=lambda: known | {"NEWCO"})
    assert code == 0 and "1 added ['NEWCO'], 1 removed ['S000']" in out
    assert "NEWCO" in json.loads((tmp_path / "kse100.json").read_text())["symbols"]


def test_dry_run_does_not_write_the_list(tmp_path):
    syms, known = raw_index()
    run(["--list-only", "--dry-run"], FakeTable(), FakePsx({}), tmp_path=tmp_path, fetch_index=lambda: syms, fetch_symbols=lambda: known)
    assert not (tmp_path / "kse100.json").exists()


def test_a_broken_index_page_changes_nothing(tmp_path):
    code, out = run(["--list-only"], FakeTable(), FakePsx({}), tmp_path=tmp_path,
                    fetch_index=lambda: ["OGDC"] * 3, fetch_symbols=lambda: {"OGDC"})
    assert code == 1 and not (tmp_path / "kse100.json").exists()


def test_prices_run_over_the_stored_list(tmp_path):
    (tmp_path / "kse100.json").write_text(json.dumps({"index": "KSE100", "fetched_utc": "2026-12-08T14:00:00+00:00", "count": 2,
                                                      "symbols": ["AAA", "BBB"], "shown_as": {}}))
    psx = FakePsx({"AAA": history("2026-12-01", "2026-12-08"), "BBB": history("2026-12-01", "2026-12-08")})
    code, _ = run([], FakeTable(), psx, tmp_path=tmp_path)
    assert code == 0 and psx.calls == ["AAA", "BBB"]


# --- appending --------------------------------------------------------------------------

def test_new_ticker_gets_its_whole_history():
    table = FakeTable()
    code, out = run(["--tickers", "NEW"], table, FakePsx({"NEW": history("2016-12-08", "2026-12-08")}))
    assert code == 0
    assert len(table.rows["NEW"]) == len(pd.bdate_range("2016-12-08", "2026-12-08"))
    assert "new ticker" in out


def test_only_rows_newer_than_the_stored_newest_are_appended():
    table = FakeTable({"OGDC": stored_rows("2026-09-01", "2026-10-13")})
    code, out = run(["--tickers", "OGDC"], table, FakePsx({"OGDC": history("2026-09-01", "2026-12-08")}))
    assert code == 0
    added = [d for d in table.rows["OGDC"] if d > date(2026, 10, 13)]
    assert len(added) == len(pd.bdate_range("2026-10-14", "2026-12-08"))
    assert "0 differ" in out


def test_shorter_history_from_psx_deletes_nothing():
    old = stored_rows("2016-10-13", "2026-10-13")
    table = FakeTable({"OGDC": old})
    run(["--tickers", "OGDC"], table, FakePsx({"OGDC": history("2016-12-08", "2026-12-08")}))
    for d, row in old.items():                                   # every stored row is still there, unchanged
        assert table.rows["OGDC"][d] == row
    assert max(table.rows["OGDC"]) == date(2026, 12, 8)


def test_rerun_adds_zero_rows():
    table = FakeTable({"OGDC": stored_rows("2026-09-01", "2026-10-13")})
    psx = FakePsx({"OGDC": history("2026-09-01", "2026-12-08")})
    run(["--tickers", "OGDC"], table, psx)
    before = dict(table.rows["OGDC"])
    code, out = run(["--tickers", "OGDC"], table, psx)
    assert code == 0 and table.rows["OGDC"] == before
    assert "added     0 rows" in out and table.appends == [("OGDC", len(pd.bdate_range("2026-10-14", "2026-12-08")))]


def test_overlapping_rows_that_differ_are_counted_and_not_overwritten():
    table = FakeTable({"OGDC": stored_rows("2026-10-01", "2026-10-13")})
    changed = {pd.Timestamp("2026-10-06"), pd.Timestamp("2026-10-08")}
    psx = FakePsx({"OGDC": history("2026-10-01", "2026-10-20", close=lambda d: 150.0 if d in changed else 100.0)})
    code, out = run(["--tickers", "OGDC"], table, psx)
    assert code == 0
    assert table.rows["OGDC"][date(2026, 10, 6)][3] == 100.0       # stored close kept
    assert "2 differ" in out and "DIFFER in ['close', 'high', 'low', 'open']" in out and "2026-10-06" in out
    assert "2 stored rows differ from PSX (kept)" in out


def test_volume_and_flag_differences_are_counted_too():
    stored = stored_rows("2026-10-01", "2026-10-13")
    stored[date(2026, 10, 7)] = stored[date(2026, 10, 7)][:4] + (999, True)
    _, out = run(["--tickers", "OGDC"], FakeTable({"OGDC": stored}), FakePsx({"OGDC": history("2026-10-01", "2026-10-13")}))
    assert "DIFFER in ['is_anomaly', 'volume']" in out


def test_a_gap_in_the_stored_rows_is_reported_not_filled():
    stored = stored_rows("2026-10-01", "2026-10-13")
    del stored[date(2026, 10, 7)]
    table = FakeTable({"OGDC": stored})
    _, out = run(["--tickers", "OGDC"], table, FakePsx({"OGDC": history("2026-10-01", "2026-10-13")}))
    assert date(2026, 10, 7) not in table.rows["OGDC"]
    assert "1 older PSX rows not in the database (not added)" in out


def test_todays_row_waits_for_the_close():
    table = FakeTable({"OGDC": stored_rows("2026-12-01", "2026-12-07")})
    psx = FakePsx({"OGDC": history("2026-12-01", "2026-12-08")})
    _, out = run(["--tickers", "OGDC"], table, psx, now=MORNING)
    assert max(table.rows["OGDC"]) == date(2026, 12, 7) and "held back" in out
    run(["--tickers", "OGDC"], table, psx, now=EVENING)
    assert max(table.rows["OGDC"]) == date(2026, 12, 8)


def test_a_row_without_a_price_fails_the_ticker():
    df = history("2026-12-01", "2026-12-08")
    df.loc[0, "close"] = float("nan")
    table = FakeTable()
    code, out = run(["--tickers", "AAA"], table, FakePsx({"AAA": df}))
    assert "AAA" not in table.rows and "FAILED  validate: StructureChangedError" in out


def test_dry_run_writes_nothing_and_says_what_it_would_add():
    table = FakeTable({"OGDC": stored_rows("2026-12-01", "2026-12-03")})
    code, out = run(["--tickers", "OGDC", "--dry-run"], table, FakePsx({"OGDC": history("2026-12-01", "2026-12-08")}))
    assert code == 0 and table.appends == [] and max(table.rows["OGDC"]) == date(2026, 12, 3)
    assert "would add     3 rows" in out and "DRY RUN, nothing written" in out


def test_xd_symbol_given_on_the_command_line_is_stripped():
    psx = FakePsx({"SNGP": history("2026-12-01", "2026-12-08")})
    run(["--tickers", "SNGPXD"], FakeTable(), psx)
    assert psx.calls == ["SNGP"]


# --- failures ---------------------------------------------------------------------------

def test_one_failing_ticker_does_not_stop_the_others_and_its_message_is_not_printed():
    table = FakeTable()
    psx = FakePsx({"AAA": history("2026-12-01", "2026-12-08"), "BAD": ServerError("https://example.invalid/secret down"),
                   "CCC": history("2026-12-01", "2026-12-08")})
    code, out = run(["--tickers", "AAA", "BAD", "CCC"], table, psx)
    assert code == 0 and set(table.rows) == {"AAA", "CCC"}
    assert "BAD       FAILED  fetch: ServerError" in out
    assert "example.invalid" not in out and not re.search(r"https?://", out)


def test_more_than_five_failures_exit_non_zero():
    bad = {f"B{i}": ServerError("down") for i in range(6)}
    code, out = run(["--tickers", *bad], FakeTable(), FakePsx(bad))
    assert code == 1 and "0 ok, 6 failed" in out
    code, _ = run(["--tickers", *list(bad)[:5]], FakeTable(), FakePsx(bad))
    assert code == 0


def test_a_refusal_by_psx_stops_the_run():
    psx = FakePsx({"AAA": history("2026-12-01", "2026-12-08"), "BBB": BlockedError("403"), "CCC": history("2026-12-01", "2026-12-08")})
    code, out = run(["--tickers", "AAA", "BBB", "CCC"], FakeTable(), psx)
    assert code == 1 and psx.calls == ["AAA", "BBB"]
    assert "STOPPED" in out and "1 not attempted" in out


def test_a_database_error_fails_only_that_ticker():
    class Flaky(FakeTable):
        def append(self, ticker, rows, after, fetched_at):
            if ticker == "BAD":
                raise EvidenceDbError("database error (OperationalError, sqlstate None).")
            return super().append(ticker, rows, after, fetched_at)
    table = Flaky()
    psx = FakePsx({t: history("2026-12-01", "2026-12-08") for t in ("AAA", "BAD")})
    code, out = run(["--tickers", "BAD", "AAA"], table, psx)
    assert code == 0 and "BAD       FAILED  write: EvidenceDbError" in out and "AAA" in table.rows


def test_every_fetch_waits_for_the_throttle():
    waits = []
    throttle = Throttle(5.0, sleep=waits.append, clock=lambda: 0.0)
    psx = FakePsx({t: history("2026-12-01", "2026-12-08") for t in ("AAA", "BBB", "CCC")})
    up.main(["--tickers", "AAA", "BBB", "CCC"], table=FakeTable(), fetch=psx, throttle=throttle, now=lambda: EVENING, out=io.StringIO())
    assert waits == [5.0, 5.0]                     # no wait before the first request, the full gap before each later one


# --- the SQL can only add rows -----------------------------------------------------------

def test_the_script_has_no_update_or_delete():
    source = SCRIPT.read_text(encoding="utf-8")
    sql = " ".join(v for k, v in vars(up).items() if k.endswith("_SQL"))
    assert "ON CONFLICT (ticker, date) DO NOTHING" in up.APPEND_SQL
    assert not re.search(r"\b(UPDATE|DELETE|TRUNCATE|DROP)\b", sql)
    assert not re.search(r"\b(DELETE FROM|TRUNCATE|DROP TABLE|DO UPDATE)\b", source)


def test_pg_table_refuses_rows_on_or_before_the_stored_newest_date_without_connecting():
    t = up.PgPriceTable("postgresql://u:p@example.invalid/db", read_only=False)
    with pytest.raises(EvidenceDbError, match="refusing"):
        t.append("OGDC", [(date(2026, 10, 13), (1.0, 1.0, 1.0, 1.0, 1, False))], date(2026, 10, 13), EVENING)
    with pytest.raises(EvidenceDbError, match="read-only"):
        up.PgPriceTable("postgresql://u:p@example.invalid/db", read_only=True).append("OGDC", [], None, EVENING)


def test_last_final_day_uses_pakistan_time():
    assert up.last_final_day(datetime(2026, 12, 8, 12, 59, tzinfo=timezone.utc)) == date(2026, 12, 7)   # 17:59 PKT
    assert up.last_final_day(datetime(2026, 12, 8, 13, 0, tzinfo=timezone.utc)) == date(2026, 12, 8)    # 18:00 PKT
    assert up.last_final_day(datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)) == date(2026, 12, 8)    # 01:00 PKT on the 9th
