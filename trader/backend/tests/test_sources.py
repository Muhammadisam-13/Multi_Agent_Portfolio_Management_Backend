"""The two price sources: project User-Agent, no proxy, error mapping, table parsing, pinned version."""

from pathlib import Path

import pytest

from app.core.config import Settings
from app.data.fetch.client import PoliteClient
from app.data.fetch.dps_session import DpsSession
from app.data.fetch.errors import BlockedError, ServerError, StructureChangedError
from app.data.quant import sources
from app.data.quant.sources import PsxdataSource, PsxDpsSource, make_sources, parse_history_table
from tests.quant_helpers import FIXTURES

HTML = (FIXTURES / "historical_sample.html").read_text(encoding="utf-8")


def test_psxdata_scraper_uses_our_user_agent_and_ignores_proxies():
    scraper = PsxdataSource(Settings(_env_file=None))._build_scraper()
    for session in (scraper._session, scraper._token_provider._session):
        assert "FaithfulTrader" in session.headers["User-Agent"] and "Mozilla" not in session.headers["User-Agent"]
        assert session.trust_env is False                              # HTTP_PROXY / HTTPS_PROXY are not picked up
    assert scraper._proxies is None


def test_psxdata_version_must_match_the_pin(monkeypatch):
    import psxdata
    monkeypatch.setattr(psxdata, "__version__", "9.9.9")
    with pytest.raises(Exception, match="pinned"):
        PsxdataSource(Settings(_env_file=None)).fetch_history("OGDC")


def test_pinned_version_matches_requirements():
    reqs = (Path(sources.__file__).parents[3] / "requirements.txt").read_text(encoding="utf-8")
    assert f"psxdata=={sources.PSXDATA_VERSION}" in reqs


class FakeScraper:
    def __init__(self, error):
        self.error, self.calls = error, []

    def fetch(self, symbol):
        self.calls.append(symbol)
        raise self.error


@pytest.mark.parametrize("name, expected", [
    ("PSXAuthError", BlockedError), ("PSXRateLimitError", BlockedError),
    ("PSXConnectionError", ServerError), ("PSXServerError", ServerError), ("PSXParseError", StructureChangedError),
])
def test_psxdata_errors_map_to_ours(name, expected):
    import psxdata.exceptions as ex
    scraper = FakeScraper(getattr(ex, name)("boom"))
    with pytest.raises(expected):
        PsxdataSource(Settings(_env_file=None), scraper=scraper).fetch_history("OGDC")
    assert scraper.calls == ["OGDC"]                                   # one call, no extra retries from us


def test_psxdata_refusal_message_names_the_token_and_that_nothing_else_is_tried():
    import psxdata.exceptions as ex
    with pytest.raises(BlockedError, match="X-Req-Id.*no other source"):
        PsxdataSource(Settings(_env_file=None), scraper=FakeScraper(ex.PSXAuthError("403"))).fetch_history("OGDC")


# --- direct source ------------------------------------------------------------------------------

def test_parse_history_table():
    df = parse_history_table(HTML, "OGDC")
    assert len(df) == 2                                                # the unreadable row is dropped
    assert df.iloc[0].to_dict() == {"date": __import__("datetime").date(2026, 11, 10), "open": 10.0, "high": 11.0,
                                    "low": 9.5, "close": 10.5, "volume": 1200000.0}


@pytest.mark.parametrize("html, match", [
    ("<p>nothing</p>", "no table"),
    ("<table><tr><th>DATE</th><th>CLOSE</th></tr></table>", "lacks columns"),
    ("<table><thead><tr><th>DATE</th><th>OPEN</th><th>HIGH</th><th>LOW</th><th>CLOSE</th><th>VOLUME</th></tr></thead><tbody></tbody></table>", "no readable rows"),
])
def test_parse_history_table_rejects_changed_pages(html, match):
    with pytest.raises(StructureChangedError, match=match):
        parse_history_table(html, "OGDC")


class FakeDpsClient:
    def __init__(self):
        self.gets, self.posts = [], []

    def get_text(self, url, headers=None, params=None):
        self.gets.append(url)
        return '<script>window.__ps = {"_k": "' + "K" * 24 + '"};</script>'

    def post_text(self, url, data, headers=None):
        self.posts.append((url, data, headers))
        return HTML


def test_direct_source_posts_the_symbol_with_the_pages_token():
    client = FakeDpsClient()
    df = PsxDpsSource(Settings(_env_file=None), session=DpsSession(client, token_page="https://dps.psx.com.pk/")).fetch_history("OGDC")
    assert len(df) == 2
    url, data, headers = client.posts[0]
    assert url == "https://dps.psx.com.pk/historical" and data == {"symbol": "OGDC"}
    assert headers["X-Req-Id"] == "K" * 24 and headers["X-Requested-With"] == "XMLHttpRequest"


def test_direct_source_uses_the_polite_client_with_the_project_user_agent():
    s = Settings(_env_file=None)
    src = PsxDpsSource(s, client=PoliteClient(s, live=False))
    assert "FaithfulTrader" in src._client.user_agent


def test_make_sources_follows_price_source_and_the_other_is_the_fallback():
    p, f = make_sources(Settings(_env_file=None, price_source="psxdata"))
    assert (p.name, f.name) == ("psxdata", "psx_dps")
    p, f = make_sources(Settings(_env_file=None))
    assert (p.name, f.name) == ("psx_dps", "psxdata")


def test_index_sources_point_at_the_portal_root_not_a_company_page():
    for src in (PsxDpsSource(Settings(_env_file=None)), PsxdataSource(Settings(_env_file=None))):
        assert src.source_url("OGDC") == "https://dps.psx.com.pk/company/OGDC"
        assert src.source_url("KSE100", "index") == "https://dps.psx.com.pk/"
