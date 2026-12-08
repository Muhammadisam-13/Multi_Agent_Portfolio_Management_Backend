"""Builder options for demo-v5, with fakes only: merging cached results pages, cached-PDFs-only announcements, a names file, the names script."""
import importlib.util
import io
import json
import socket
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from mizan.data import build_snapshot as bs
from mizan.fetcher.base import FetchResult
from mizan.fetcher.cache import PageCache
from mizan.fetcher.config import FetchConfig
from mizan.fetcher.results_table import URL, FinancialResultsFetcher
from tests.test_announcements import ROWS, FakeClient, FakeDps, good_pdfs, make_fetcher
from tests.test_results_table import NAME_MAP, SAMPLE

NS = "financial_announcements"
OLD = datetime(2026, 10, 13, 8, 19, tzinfo=timezone.utc)
NEW = datetime(2026, 12, 8, 15, 31, tzinfo=timezone.utc)
APRIL_HEADER = '<tr><th colspan="9"><h4> Apr 13, 2026</h4></th></tr>'
APRIL_ROW = ('<tr><td>Beta Bank Limited</td><td>17:11:42</td><td>31/12/2025(HYR)</td><td>-</td><td>33,738.884 (CS)</td>'
             '<td>16,150.073 (CS)</td><td>11.00</td><td>-</td><td>-</td></tr>')
NOV = ('<tr><th colspan="9"><h4> Nov 20, 2026</h4></th></tr><tr><td>Beta Bank Limited</td><td>10:00:00</td><td>30/09/2026(IIIQ)</td>'
       '<td>-</td><td>20.000 (UCS)</td><td>10.000 (UCS)</td><td>0.30</td><td>-</td><td>-</td></tr>')
OCT12 = '<tr><th colspan="9"><h4> Oct 12, 2026</h4></th></tr>'


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("these tests must not open a connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)


def new_page() -> str:
    """The later page: April has scrolled off, a November filing is new, and PSX corrected Alpha's book-closure dates."""
    assert APRIL_HEADER in SAMPLE and APRIL_ROW in SAMPLE and OCT12 in SAMPLE
    page = SAMPLE.replace(APRIL_HEADER, "").replace(APRIL_ROW, "").replace(OCT12, NOV + OCT12)
    return page.replace("09/10/2026 - 16/10/2026", "09/10/2026 - 20/10/2026")


def two_pages(tmp_path) -> PageCache:
    cache = PageCache(tmp_path)
    cache.put(NS, SAMPLE, URL, OLD)
    cache.put(NS, new_page(), URL, NEW)
    return cache


def fetcher(cache):
    return FinancialResultsFetcher(FetchConfig(live=False), name_map=NAME_MAP, cache=cache)


# --- page cache and merged results ----------------------------------------------------

def test_page_cache_lists_every_copy_oldest_first(tmp_path):
    cache = two_pages(tmp_path)
    assert [p.fetched_utc for p in cache.all(NS)] == [OLD, NEW]
    assert cache.latest(NS).fetched_utc == NEW
    assert cache.all("nothing-here") == []


def test_default_fetch_still_reads_only_the_newest_page(tmp_path):
    items = fetcher(two_pages(tmp_path)).fetch(["ALPH", "BETA"]).items
    assert not any(i.date == date(2026, 4, 13) for i in items)


def test_all_pages_keeps_older_filings_and_adds_new_ones(tmp_path):
    result = fetcher(two_pages(tmp_path)).fetch(["ALPH", "BETA"], all_pages=True)
    dates = sorted({i.date for i in result.items})
    assert date(2026, 4, 13) in dates and date(2026, 11, 20) in dates
    assert len({i.id for i in result.items}) == len(result.items)
    assert sum("results table page fetched" in w for w in result.warnings) == 2


def test_where_a_filing_differs_the_newest_copy_wins_and_is_named(tmp_path):
    result = fetcher(two_pages(tmp_path)).fetch(["ALPH"], all_pages=True)
    alpha = [i for i in result.items if "Share transfer books closed" in i.text and i.date == date(2026, 10, 12)]
    assert len(alpha) == 1 and "20/10/2026" in alpha[0].text
    assert any("differs between cached pages" in w and alpha[0].id in w for w in result.warnings)


def test_until_drops_results_after_the_snapshot_end(tmp_path):
    result = fetcher(two_pages(tmp_path)).fetch(["ALPH", "BETA"], all_pages=True, until=date(2026, 10, 12))
    assert max(i.date for i in result.items) == date(2026, 10, 12)
    assert any("dropped 1 results items dated after 2026-10-12" in w for w in result.warnings)


def test_only_the_asked_tickers_are_kept_when_merging(tmp_path):
    items = fetcher(two_pages(tmp_path)).fetch(["BETA"], all_pages=True).items
    assert {i.ticker for i in items} == {"BETA"}


# --- announcements with cached PDFs only -------------------------------------------------

def test_cached_pdfs_only_reads_the_cache_and_downloads_nothing(tmp_path):
    pdfs = good_pdfs(tmp_path)
    cache_dir = tmp_path / "c"
    (cache_dir / "announcement_pdfs").mkdir(parents=True)
    (cache_dir / "announcement_pdfs" / "900001.pdf").write_bytes(pdfs["900001"])
    client, dps = FakeClient(pdfs), FakeDps(ROWS)
    result = make_fetcher(cache_dir, client=client, dps=dps, download_pdfs=False).fetch(["ALPH"])
    by_id = {i.id: i for i in result.items}
    assert client.requested == [] and dps.calls                        # lists fetched, no PDF downloaded
    assert "first gas from the new well" in by_id["ALPH-ANN-900001"].text
    assert "The attached PDF was not downloaded." in by_id["ALPH-ANN-900002"].text
    assert not (cache_dir / "announcement_pdfs" / "900002.pdf").exists()


def test_downloading_stays_the_default(tmp_path):
    client = FakeClient(good_pdfs(tmp_path))
    make_fetcher(tmp_path / "c", client=client).fetch(["ALPH"])
    assert len(client.requested) == 3


# --- build_snapshot wiring ---------------------------------------------------------------

class Recorder:
    calls = []

    def __init__(self, config, name_map=None, **kw):
        Recorder.calls.append(("results_init", name_map))

    def fetch(self, tickers, **kw):
        Recorder.calls.append(("results_fetch", kw))
        return FetchResult(items=[], warnings=[])


class AnnRecorder:
    def __init__(self, config, start, end, **kw):
        Recorder.calls.append(("announcements", kw.get("download_pdfs")))

    def fetch(self, tickers):
        return FetchResult(items=[], warnings=[])


@pytest.fixture
def recorded(monkeypatch):
    Recorder.calls = []
    monkeypatch.setattr(bs, "FinancialResultsFetcher", Recorder)
    import mizan.fetcher.announcements as ann
    monkeypatch.setattr(ann, "AnnouncementsFetcher", AnnRecorder)
    return Recorder.calls


def test_builder_passes_the_new_options_and_records_them(tmp_path, recorded):
    names = tmp_path / "names.json"
    names.write_text(json.dumps({"ALPH": ["Alpha Oil & Gas Limited"]}))
    bs.main(["--name", "s", "--tickers", "ALPH", "--start", "2026-04-13", "--end", "2026-12-08", "--no-prices", "--announcements",
             "--names-file", str(names), "--all-results-pages", "--cached-pdfs-only", "--out-dir", str(tmp_path)])
    assert recorded[0] == ("results_init", {"alpha oil & gas limited": "ALPH"})
    assert recorded[1] == ("results_fetch", {"all_pages": True, "until": date(2026, 12, 8)})
    assert recorded[2] == ("announcements", False)
    manifest = json.loads((tmp_path / "s" / "manifest.json").read_text())
    assert manifest["names_file"]["path"] == "names.json" and len(manifest["names_file"]["sha256"]) == 64
    assert "newest wins" in manifest["results_pages"] and "none downloaded" in manifest["announcement_pdfs"]


def test_builder_defaults_are_unchanged(tmp_path, recorded):
    bs.main(["--name", "s", "--tickers", "ALPH", "--start", "2026-04-13", "--end", "2026-12-08", "--no-prices", "--announcements",
             "--out-dir", str(tmp_path)])
    assert recorded == [("results_init", None), ("results_fetch", {}), ("announcements", True)]
    manifest = json.loads((tmp_path / "s" / "manifest.json").read_text())
    assert not {"names_file", "results_pages", "announcement_pdfs"} & set(manifest)


@pytest.mark.parametrize("argv", [["--no-prices", "--all-results-pages"], ["--no-prices", "--cached-pdfs-only"]])
def test_builder_refuses_options_without_what_they_need(tmp_path, argv):
    with pytest.raises(SystemExit):
        bs.main(["--name", "s", "--tickers", "ALPH", "--out-dir", str(tmp_path)] + argv)


# --- the names script ----------------------------------------------------------------------

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "make_kse100_names.py"
spec = importlib.util.spec_from_file_location("make_kse100_names", SCRIPT)
mk = importlib.util.module_from_spec(spec)
sys.modules["make_kse100_names"] = mk
spec.loader.exec_module(mk)


def test_names_keep_existing_entries_and_add_psxdata_names():
    out = mk.build_names(["OGDC", "GAL", "PPL"], {"OGDC": ["Oil & Gas Development Company Limited"]},
                         {"OGDC": "Something Else", "GAL": "Ghandhara Automobiles Limited", "PPL": "Pakistan Petroleum Limited"})
    assert out["OGDC"] == ["Oil & Gas Development Company Limited"]                       # unchanged from ticker_names.json
    assert out["GAL"] == ["Ghandhara Automobiles Limited", "Ghandhara Automobile"]        # the results-page spelling added
    assert out["PPL"] == ["Pakistan Petroleum Limited"]


def test_names_refuse_a_name_for_two_tickers_and_missing_names():
    with pytest.raises(ValueError, match="both"):
        mk.build_names(["AAA", "BBB"], {}, {"AAA": "Same Name Limited", "BBB": "same  name limited"}, extra={})
    with pytest.raises(ValueError, match="no company name"):
        mk.build_names(["AAA"], {}, {}, extra={})


def test_names_script_writes_only_without_dry_run_and_hides_fetch_errors(tmp_path):
    (tmp_path / "kse.json").write_text(json.dumps({"symbols": ["OGDC", "PPL"]}))
    (tmp_path / "tn.json").write_text(json.dumps({"OGDC": ["Oil & Gas Development Company Limited"]}))
    kw = dict(out_path=tmp_path / "out.json", list_path=tmp_path / "kse.json", names_path=tmp_path / "tn.json")
    fetch = lambda: {"PPL": "Pakistan Petroleum Limited"}                                  # noqa: E731
    assert mk.main(["--dry-run"], fetch=fetch, out=io.StringIO(), **kw) == 0 and not (tmp_path / "out.json").exists()
    assert mk.main([], fetch=fetch, out=io.StringIO(), **kw) == 0
    assert json.loads((tmp_path / "out.json").read_text())["PPL"] == ["Pakistan Petroleum Limited"]

    def broken():
        raise ConnectionError("https://example.invalid/secret")
    buf = io.StringIO()
    assert mk.main([], fetch=broken, out=buf, **kw) == 1
    assert "ConnectionError" in buf.getvalue() and "example.invalid" not in buf.getvalue()
