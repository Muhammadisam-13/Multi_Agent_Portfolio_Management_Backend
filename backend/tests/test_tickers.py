# Ticker part of Multi_Agent_Portfolio_Management_Backend/tests/test_store_and_tickers.py (commit ac2b73f), adapted to
# the universe file (sector, indices) and extended with the tickers-file reader.
import json

import pytest

from app.data.tickers import UNIVERSE_PATH, load_tickers, load_universe, read_tickers_file


def test_repo_universe_loads_in_order_with_sectors():
    uni = load_universe()
    assert 25 <= len(uni.stocks) <= 40
    first = uni.stocks[0]
    assert (first.ticker, first.company_name, first.sector) == (
        "OGDC", "Oil & Gas Development Company Limited", "Oil & Gas Exploration Companies")
    assert uni.benchmark.code == "KSE100"
    assert uni.get("hbl").sector == "Commercial Banks" and uni.get("NOPE") is None


def test_universe_covers_the_ten_comparison_tickers():
    have = set(load_universe().tickers())
    assert {"OGDC", "PPL", "PSO", "HUBC", "LUCK", "FFC", "MCB", "UBL", "HBL"} <= have


def test_ticker_file_validation(tmp_path):
    path = tmp_path / "t.json"

    def write(stocks, indices=None):
        path.write_text(json.dumps({"stocks": stocks, "indices": indices or [
            {"code": "KSE100", "role": "benchmark"}]}), encoding="utf-8")

    write([{"ticker": "aaa", "names": ["Alpha Ltd", "Old Alpha"], "sector": "Cement"}])
    t = load_tickers(path)[0]
    assert (t.ticker, t.company_name, t.names, t.sector) == ("AAA", "Alpha Ltd", ("Alpha Ltd", "Old Alpha"), "Cement")

    for bad in ([{"ticker": "AAA", "names": [], "sector": "x"}],
                [{"ticker": "AAA", "names": "Alpha", "sector": "x"}],
                [{"ticker": "AAA", "names": [""], "sector": "x"}],
                [{"ticker": "AAA", "names": ["A"]}],
                [{"names": ["A"], "sector": "x"}]):
        write(bad)
        with pytest.raises(ValueError):
            load_tickers(path)
    write([{"ticker": "AAA", "names": ["A"], "sector": "x"}, {"ticker": "aaa", "names": ["B"], "sector": "x"}])
    with pytest.raises(ValueError, match="duplicate"):
        load_tickers(path)
    write([{"ticker": "AAA", "names": ["A"], "sector": "x"}], indices=[{"code": "X", "role": "sector"}])
    with pytest.raises(ValueError, match="benchmark"):
        load_universe(path)
    path.write_text('["AAA"]', encoding="utf-8")
    with pytest.raises(ValueError):
        load_universe(path)


def test_read_tickers_file_text_and_json(tmp_path):
    txt = tmp_path / "t.txt"
    txt.write_text("# my list\nogdc\nhbl  # bank\n\n", encoding="utf-8")
    assert read_tickers_file(txt) == ["OGDC", "HBL"]
    txt.write_text("OGDC\nogdc\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        read_tickers_file(txt)
    txt.write_text("# nothing\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no tickers"):
        read_tickers_file(txt)
    assert "OGDC" in read_tickers_file(UNIVERSE_PATH)


def test_every_repo_ticker_was_checked_against_psx_and_stale_symbols_are_gone():
    uni = load_universe()
    assert all(s.verified_on == "2026-11-11" for s in uni.stocks)                # nothing in the universe is "from memory"
    assert "ENGRO" not in uni.tickers() and "ENGROH" in uni.tickers()             # ENGRO's history ends 2025-01-03; Engro Holdings trades now
    raw = json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))
    assert all(s["history"]["last"] == "2026-11-11" and s["median_traded_value_120d_mpkr"] >= 100 for s in raw["stocks"])
    assert {e["ticker"] for e in raw["excluded_for_liquidity"]}.isdisjoint(uni.tickers())
