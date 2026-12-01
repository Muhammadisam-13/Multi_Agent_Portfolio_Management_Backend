"""Prompt 8: the paper portfolio (fills at the next open with fees, pending orders, stops and targets on later highs and lows, the same-day tie, gaps,
cash cuts) and the outcome tracker (a past as_of resolved, the refusal when later data is missing, debate outcomes, the summary)."""

from datetime import date, datetime, timezone

import pandas as pd
import pytest

from app.db import make_engine
from app.eval.outcomes import OutcomeNotReady, direction_result, resolve, summary
from app.portfolio.builder import build_suggestion
from app.portfolio.debates import DebateSource
from app.portfolio.fees import fees, side_pct
from app.portfolio.market import MarketData
from app.portfolio.paper import PaperBook, PaperError
from app.portfolio.schemas import Action, PortfolioStats, PortfolioSuggestion
from app.portfolio.tables import PortfolioRepository
from tests.portfolio_helpers import AS_OF, debate_repo, holding, market, pred, profile, psettings, run_with, store_runs

DAYS = [date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7), date(2026, 1, 8), date(2026, 1, 9)]


def hand_market(s, rows, ticker="OGDC") -> MarketData:
    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close"])
    df["volume"] = 1e6
    return MarketData({ticker: df}, "hand", s)


def mini(actions, as_of=DAYS[0], capital=100_000.0, holdings=(), h=2) -> PortfolioSuggestion:
    return PortfolioSuggestion(suggestion_id=f"s{datetime.now().timestamp()}".replace(".", ""), created_at=datetime.now(timezone.utc), as_of=as_of,
                               snapshot="hand", horizon_days=h, level="L1", max_debates=3, risk_level="moderate", risk_params={},
                               profile=profile(capital_pkr=capital, holdings=list(holdings)), equity_pkr=capital, capital_pkr=capital, actions=actions,
                               exclusions=[], shortlist=[], portfolio=PortfolioStats(available=False), feasibility="", warnings=[])


def buy(qty=100, stop=95.0, target=105.0, ref=100.0) -> Action:
    return Action(ticker="OGDC", sector="Oil & Gas Exploration Companies", action="BUY", quantity=qty, reference_price=ref, stop_price=stop,
                  target_price=target)


@pytest.fixture
def s(tmp_path):
    return psettings(tmp_path)


def book(s, rows):
    eng = make_engine(s)
    return PaperBook(eng, hand_market(s, rows), s), PortfolioRepository(eng)


def save(repo, sug):
    repo.save_suggestion(sug)
    return sug


BASE = [(DAYS[0], 100, 100, 100, 100)]


def test_a_buy_fills_at_the_next_open_with_fees_and_hits_the_target(s):
    b, repo = book(s, BASE + [(DAYS[1], 101, 102, 99.5, 101), (DAYS[2], 101, 106, 99, 104)])
    st = b.accept(save(repo, mini([buy()])))
    t = st["trades"][0]
    f = fees("buy", 100, 101.0, s)
    assert t["status"] == "filled" and t["fill_date"] == str(DAYS[1]) and t["fill_price"] == 101 and t["fees_pkr"] == f.total_pkr
    exit_ = st["trades"][1]
    assert exit_["reason"] == "target" and exit_["fill_price"] == 105 and exit_["fill_date"] == str(DAYS[2])
    g = fees("sell", 100, 105.0, s)
    assert st["cash_pkr"] == pytest.approx(100_000 - 10_100 - f.total_pkr + 10_500 - g.total_pkr, abs=0.02)
    assert st["closed_positions"][0]["exit_reason"] == "target" and not st["open_positions"]


def test_same_day_tie_is_the_stop_and_a_gap_fills_at_the_open(s):
    b, repo = book(s, BASE + [(DAYS[1], 100, 101, 99, 100), (DAYS[2], 100, 106, 94, 100)])
    st = b.accept(save(repo, mini([buy()])))
    assert st["closed_positions"][0]["exit_reason"] == "stop" and st["closed_positions"][0]["exit_price"] == 95
    s2 = psettings(s.data_dir / "gap")
    b, repo = book(s2, BASE + [(DAYS[1], 100, 101, 99, 100), (DAYS[2], 90, 91, 89, 90)])
    st = b.accept(save(repo, mini([buy()])))
    assert st["closed_positions"][0]["exit_reason"] == "stop_at_open" and st["closed_positions"][0]["exit_price"] == 90
    assert "opened through" in st["trades"][1]["note"]


def test_an_order_stays_pending_until_the_next_day_is_in_the_data_and_update_is_idempotent(s):
    eng = make_engine(s)
    repo = PortfolioRepository(eng)
    sug = save(repo, mini([buy()]))
    st = PaperBook(eng, hand_market(s, BASE), s).accept(sug)
    assert st["trades"][0]["status"] == "pending" and "waiting for the next trading day" in st["trades"][0]["note"] and st["cash_pkr"] == 100_000
    later = PaperBook(eng, hand_market(s, BASE + [(DAYS[1], 102, 103, 101, 102)]), s)
    later.update()
    one = later.state()
    later.update()
    assert later.state() == one and one["trades"][0]["status"] == "filled" and one["open_positions"][0]["checked_through"] == str(DAYS[1])
    more = PaperBook(eng, hand_market(s, BASE + [(DAYS[1], 102, 103, 101, 102), (DAYS[2], 102, 103, 94, 96)]), s)
    more.update()
    assert more.state()["closed_positions"][0]["exit_reason"] == "stop"           # checked on the later day only


def test_accepting_twice_is_refused_and_a_buy_is_cut_to_the_cash(s):
    b, repo = book(s, BASE + [(DAYS[1], 100, 101, 99, 100)])
    sug = save(repo, mini([buy(qty=2000)], capital=50_000))
    st = b.accept(sug)
    per = 100 * (1 + side_pct("buy", 100, s) / 100)
    assert st["trades"][0]["quantity"] == int(50_000 // per) and "cut from 2000" in st["trades"][0]["note"]
    with pytest.raises(PaperError, match="already accepted"):
        b.accept(sug)


def test_selling_a_profile_holding_and_marks(s):
    b, repo = book(s, BASE + [(DAYS[1], 98, 99, 97, 98.5)])
    sell = Action(ticker="OGDC", sector="x", action="SELL", held_quantity=500, quantity=200, reference_price=100)
    st = b.accept(save(repo, mini([sell], holdings=[holding("OGDC", 500, 90)])))
    t = st["trades"][0]
    assert t["side"] == "sell" and t["fill_price"] == 98 and t["quantity"] == 200
    pos = st["real_holdings"][0]
    assert pos["quantity"] == 300 and pos["source"] == "profile" and pos["mark_price"] == 98.5 and pos["mark_date"] == str(DAYS[1])
    assert not st["open_positions"]
    assert st["cash_pkr"] == pytest.approx(100_000 + 200 * 98 - fees("sell", 200, 98, s).total_pkr, abs=0.01)
    # the sale of a real holding is cash, not paper gain; the real holdings are not in the paper equity
    assert st["equity_pkr"] == pytest.approx(100_000, abs=0.01) and st["paper_gain_pkr"] == pytest.approx(0, abs=0.01)
    assert st["real_holdings_value_pkr"] == pytest.approx(300 * 98.5, abs=0.01)


def test_a_profile_holding_with_no_paper_fills_is_not_paper_gain(s):
    b, repo = book(s, BASE + [(DAYS[1], 150, 151, 149, 150)])
    hold = Action(ticker="OGDC", sector="x", action="HOLD", held_quantity=500, quantity=0, reference_price=100)
    st = b.accept(save(repo, mini([hold], holdings=[holding("OGDC", 500, 90)])))
    assert st["trades"] == [] and st["cash_pkr"] == 100_000
    assert st["equity_pkr"] == 100_000 and st["paper_gain_pkr"] == 0 and st["positions_value_pkr"] == 0
    assert st["real_holdings"][0]["quantity"] == 500 and st["real_holdings_value_pkr"] == 500 * 150


# --- outcomes ---------------------------------------------------------------------------

def test_direction_results():
    assert direction_result(pred("X", "up"), 0.1) == "right" and direction_result(pred("X", "up"), -0.1) == "wrong"
    assert direction_result(pred("X", "down"), -0.1) == "right" and direction_result(pred("X", abstained=True), 5) == "no call"
    assert direction_result(None, 1) == "no call"


def test_resolving_a_past_as_of_records_the_outcome_on_the_suggestion_and_the_runs(tmp_path):
    s = psettings(tmp_path)
    drepo = debate_repo(s)
    [rid] = store_runs(drepo, run_with("OGDC", pred("OGDC", "down", 0.6), pred("OGDC", "up", 0.8)))      # contested
    [rid2] = store_runs(drepo, run_with("PPL", pred("PPL", "up", 0.8), pred("PPL", "up", 0.8)))
    m = market(s)
    sug = build_suggestion(profile(holdings=[holding("HBL", 100, 230)]), m, DebateSource(drepo, s, None, stored_only=True), s, as_of=AS_OF,
                           tickers=["OGDC", "PPL"])
    repo = PortfolioRepository(make_engine(s))
    repo.save_suggestion(sug)
    out = resolve(sug, m, s, drepo, repo)
    bars = m.bars_after("PPL", AS_OF, 2)
    ppl = next(p for p in out["picks"] if p["ticker"] == "PPL")
    ref = next(a for a in sug.actions if a.ticker == "PPL").reference_price
    assert ppl["action"] == "BUY" and ppl["end_date"] == str(bars[1].date) and ppl["return_pct"] == pytest.approx((bars[1].close / ref - 1) * 100, abs=1e-3)
    assert ppl["final_result"] == ("right" if ppl["return_pct"] > 0 else "wrong") and ppl["first_hit"] in ("target", "stop", "neither")
    assert ppl["net_return_pct_if_bought"] is not None and ppl["in_history_range"] in (True, False)
    og = next(p for p in out["picks"] if p["ticker"] == "OGDC")
    assert og["action"] == "NO ACTION" and og["contested"] and og["plain_direction"] == "down" and og["final_direction"] == "up"
    hbl = next(p for p in out["picks"] if p["ticker"] == "HBL")
    assert hbl["plain_result"] == "no call" and hbl["run_id"] is None
    assert out["portfolio"]["return_pct"] is not None and out["portfolio"]["in_simulated_range"] in (True, False)
    assert repo.get_suggestion(sug.suggestion_id).outcome["picks"] == out["picks"]
    for r in (rid, rid2):
        o = drepo.get(r).outcome
        assert o["source"] == "outcome tracker" and o["suggestion_id"] == sug.suggestion_id and o["horizon_days"] == 2
    assert drepo.get(rid).outcome["plain_direction"] == "down" and drepo.get(rid).outcome["final_direction"] == "up"
    sm = summary(repo.list_suggestions())
    assert sm["resolved"] == 1 and sm["picks"] == 3 and sm["by_action"]["BUY"] == 1 and "says nothing about accuracy" in sm["note"]
    assert sum(sm["final_direction"].values()) == 3


def test_resolution_is_refused_when_the_later_data_is_missing(tmp_path):
    s = psettings(tmp_path)
    m = market(s)
    last = m.latest_date()
    drepo = debate_repo(s)
    sug = build_suggestion(profile(), m, DebateSource(drepo, s, None, stored_only=True), s, as_of=last, tickers=["OGDC"])
    repo = PortfolioRepository(make_engine(s))
    repo.save_suggestion(sug)
    with pytest.raises(OutcomeNotReady, match="0 of the 2 trading days"):
        resolve(sug, m, s, drepo, repo)
    assert repo.get_suggestion(sug.suggestion_id).outcome is None
