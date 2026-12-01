"""The universe check records history facts and the page title per ticker, and stops at the first refusal."""

from datetime import date

from app.data.fetch.client import Throttle
from app.data.fetch.errors import BlockedError, NotFoundError
from app.data.quant.prices import PriceLoader
from app.data.quant.verify_universe import check, page_facts
from tests.quant_helpers import NOW, FakeSource, PerSymbolSource, make_prices, settings

PAGE = "<html><title>OGDC | PSX Data Portal</title><body><h1>Oil &amp; Gas Development Co Ltd</h1><script>x()</script></body></html>"


class Client:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def get_text(self, url, headers=None, params=None):
        self.calls.append(url)
        a = self.answers[url.rsplit("/", 1)[1]]
        if isinstance(a, Exception):
            raise a
        return a


def run(tmp_path, answers, histories):
    st = settings(tmp_path)
    loader = PriceLoader(st, PerSymbolSource("psx_dps", histories), live=True, throttle=Throttle(0), now=lambda: NOW)
    client = Client(answers)
    return check(st, list(answers), client, loader, tmp_path / "uc", log=lambda *_: None), client


def test_page_facts_reads_title_and_headings_and_ignores_scripts():
    f = page_facts(PAGE)
    assert f["title"].startswith("OGDC") and f["headings"] == ["Oil & Gas Development Co Ltd"] and "x()" not in f["text_start"]


def test_records_first_last_rows_and_name(tmp_path):
    h = make_prices(40, last=date(2026, 11, 10))
    report, _ = run(tmp_path, {"OGDC": PAGE}, {"OGDC": h})
    rec = report["tickers"]["OGDC"]
    assert rec["history"]["rows"] == 40 and rec["history"]["last"] == "2026-11-10" and rec["page"]["headings"]
    assert report["stopped_by_refusal"] is None and (tmp_path / "uc" / "OGDC.html").exists()


def test_a_missing_page_or_history_is_recorded_not_fatal(tmp_path):
    h = make_prices(40, last=date(2026, 11, 10))
    report, _ = run(tmp_path, {"OGDC": NotFoundError("HTTP 404"), "HBL": PAGE}, {"OGDC": h, "HBL": NotFoundError("no such symbol")})
    assert "NotFoundError" in report["tickers"]["OGDC"]["page"]["error"] and "NotFoundError" in report["tickers"]["HBL"]["history"]["error"]
    assert "rows" in report["tickers"]["OGDC"]["history"]


def test_a_refusal_stops_the_run_and_keeps_what_was_checked(tmp_path):
    h = make_prices(40, last=date(2026, 11, 10))
    report, client = run(tmp_path, {"OGDC": PAGE, "PPL": BlockedError("HTTP 403"), "HBL": PAGE}, {"OGDC": h, "PPL": h, "HBL": h})
    assert "PPL" in report["stopped_by_refusal"] and list(report["tickers"]) == ["OGDC", "PPL"]
    assert not any(u.endswith("/HBL") for u in client.calls)                    # nothing after the refusal was asked
