"""Advisor build plan B5a: Q3, the portfolio advisor, as pure code (app/advisor/portfolio.py, docs/advisor/advisor-portfolio.md, D52).
Synthetic prices only (tests/advisor_fixtures.py: 40 stocks, R00-R24 debatable); no network, no model, no database. Debate views are given by
the test, as the B5b service gives them after the debates."""

import hashlib
import math
import time

import numpy as np
import pytest
from pydantic import ValidationError

import app.advisor.scorecard as scorecard_mod
from app.advisor.data import AdvisorData
from app.advisor.portfolio import KINDS, build_portfolio, intake_questions, missing_intake
from app.advisor.portfolio_schemas import PORTFOLIO_RULES, PortfolioInputError, PortfolioRequest
from app.advisor.starter_schemas import SOME_PICKS_WILL_LOSE, DebateView
from app.core.config import Settings
from app.portfolio.fees import fees
from app.portfolio.market import MarketData
from app.portfolio.risk import LEVELS
from app.portfolio.schemas import NOTICE
from app.portfolio.wording import banned_hits
from tests.advisor_fixtures import END, realistic_frames, realistic_universe

HOLD = [{"ticker": "R03", "lots": 800, "avg_cost_pkr": 100.0}, {"ticker": "R10", "lots": 500, "avg_cost_pkr": 50.0},
        {"ticker": "R30", "lots": 300, "avg_cost_pkr": 80.0}]
WIDE = {lv: {"vol_low": 0.0, "vol_high": 500.0, "drawdown_low": 0.0, "drawdown_high": 500.0} for lv in LEVELS}


def make_data(s: Settings, frames=None, n_debatable: int = 25) -> AdvisorData:
    fr = frames if frames is not None else realistic_frames(40, 600, seed=7)
    return AdvisorData(MarketData(fr, "synthetic (realistic)", s), [], s, "synthetic", realistic_universe(fr, n_debatable), sorted(fr))


_D: dict = {}


@pytest.fixture
def data() -> AdvisorData:
    if "d" not in _D:
        _D["d"] = make_data(Settings(_env_file=None))
    return _D["d"]


@pytest.fixture
def s() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def wide() -> Settings:
    """Risk bands so wide that no portfolio is above: the mechanics are tested without the band deciding."""
    return Settings(_env_file=None, advisor_risk_bands=WIDE)


def req(**kw) -> PortfolioRequest:
    base = dict(as_of=END, horizon="1_3y", risk_level="moderate", goal="balanced", holdings=HOLD, cash_pkr=50_000, new_cash_pkr=500_000)
    base.update(kw)
    return PortfolioRequest(**base)


def rid(t: str) -> str:
    return hashlib.md5(t.encode()).hexdigest()


def V(direction="up", confidence=0.8, composite=0.7, contested=False, abstained=False, t="X", as_of=END) -> DebateView:
    return DebateView(direction=direction, confidence=confidence, composite=composite, contested=contested, abstained=abstained, run_id=rid(t), as_of=as_of)


def debated(r, data, s, hold_views=None, cand=None):
    """The plan after the debates: the stocks in to_debate get `cand(t)` (default: a passing up view); holdings get `hold_views`."""
    hv = dict(hold_views or {})
    first = build_portfolio(r, data, hv, s, counterfactual=False)
    views = {**hv, **{t: (cand(t) if cand else V("up", t=t)) for t in first.to_debate}}
    p = build_portfolio(r, data, views, s)
    for _ in range(3):                                 # a rejected destination makes room for the next one: debate it too, as the job does
        if not p.to_debate:
            break
        views.update({t: (cand(t) if cand else V("up", t=t)) for t in p.to_debate})
        p = build_portfolio(r, data, views, s)
    return p, views


def cand(p, kind):
    return next(c for c in p.candidates if c.kind == kind)


def sold(c, t):
    return sum(x.shares for x in c.trades if x.ticker == t and x.side == "sell")


def bought(c):
    return {x.ticker for x in c.trades if x.side == "buy"}


# --- T0: every holding by code ------------------------------------------------------------------------------------------------------------
def test_every_holding_is_diagnosed_by_code_and_only_flagged_ones_need_attention(data, s):
    p = build_portfolio(req(), data, settings=s)
    by = {h.ticker: h for h in p.holdings}
    assert set(by) == {"R03", "R10", "R30"}
    x = by["R03"]
    assert x.over_cap and {"over_cap", "high_risk_share"} <= {f.code for f in x.flags} and x.needs_attention
    assert x.risk_share is not None and x.risk_share > 2 * LEVELS["moderate"].max_weight
    assert by["R30"].can_debate is False and [f.code for f in by["R30"].flags] == ["not_debatable"] and not by["R30"].needs_attention
    assert not by["R10"].flags and not by["R10"].needs_attention
    assert p.diagnosis.attention == ["R03"] and p.diagnosis.ok_count == 2
    for h in p.holdings:
        assert "proxy" in h.sector_proxy and h.scorecard_id == f"{h.ticker}-SCORE-{END}" and h.evidence_depth and h.price_date == END
        assert h.price_source == "synthetic (realistic)" and h.cap == LEVELS["moderate"].max_weight and h.debate is None and h.debate_row == "weak"
    assert abs(sum(h.risk_share for h in p.holdings) - 1) < 1e-3
    assert abs(sum(h.weight for h in p.holdings) + p.diagnosis.cash_weight - 1) < 1e-5
    d = p.diagnosis
    assert d.risk is not None and d.band_label in ("fits", "below", "above") and d.risk.source.startswith("computed from")
    assert "proxy" in d.proxy_note and d.holdings_count == 3 and d.max_stocks == LEVELS["moderate"].max_stocks
    assert any("above the 15% cap" in b for b in d.breaches)


def test_a_stored_debate_down_flags_the_holding(data, s):
    p = build_portfolio(req(), data, {"R10": V("down", t="R10")}, s, counterfactual=False)
    r10 = next(h for h in p.holdings if h.ticker == "R10")
    assert r10.debate_row == "down_confident" and "debate_down" in {f.code for f in r10.flags} and "R10" in p.diagnosis.attention


def low_liquidity_frames():
    fr = realistic_frames(40, 600, seed=7)
    f = fr["R11"].copy()
    f["volume"] = (f["volume"] / 1000).round()                 # about PKR 30 000 to 900 000 a day: below every level's minimum
    fr["R11"] = f
    return fr


def test_an_illiquid_holding_breaks_a_rule_and_is_sold_in_full_in_every_candidate(s):
    d = make_data(s, low_liquidity_frames())
    hold = HOLD + [{"ticker": "R11", "lots": 400, "avg_cost_pkr": 60.0}]
    p = build_portfolio(req(holdings=hold), d, settings=s)
    r11 = next(h for h in p.holdings if h.ticker == "R11")
    assert "illiquid" in {f.code for f in r11.flags} and r11.needs_attention
    for c in p.candidates:
        assert sold(c, "R11") == 400 * d.lot_size("R11").shares
        t = next(x for x in c.trades if x.ticker == "R11")
        assert t.rule == "P3_BREACH_EXIT" and t.check == "rule" and "P3_BREACH_EXIT" in c.rules


# --- minimal change ------------------------------------------------------------------------------------------------------------------------
def test_minimal_change_only_fixes_rule_breaches(data, wide):
    p, _ = debated(req(), data, wide, {"R10": V("down", t="R10")})
    m = cand(p, "minimal")
    assert {x.ticker for x in m.trades} == {"R03"} and all(x.side == "sell" and x.check == "rule" and x.rule == "P3_TRIM_CAP" for x in m.trades)
    assert m.weights_after["R03"] <= LEVELS["moderate"].max_weight + 1e-9 and not m.pending_trades and not bought(m)
    assert sold(m, "R10") == 0                                           # a confident down is acted on only by the other candidates


def corr_pair_frames():
    fr = realistic_frames(40, 600, seed=7)
    a = fr["R11"].copy()
    rng = np.random.default_rng(3)
    r = a["close"].pct_change().fillna(0).to_numpy() + rng.normal(0, 0.002, len(a))
    b = a.copy()
    b["close"] = (150 * np.cumprod(1 + r)).round(2)
    b["open"], b["high"], b["low"] = b["close"], (b["close"] * 1.005).round(2), (b["close"] * 0.995).round(2)
    fr["R12"] = b
    return fr


def test_a_correlated_pair_over_the_pair_cap_is_trimmed_in_proportion(wide):
    d = make_data(wide, corr_pair_frames())
    px = {t: float(d.market.frames[t]["close"].iloc[-1]) for t in ("R11", "R12")}
    eq = 2_000_000
    hold = [{"ticker": "R11", "lots": int(0.14 * eq / px["R11"]), "avg_cost_pkr": 50.0},
            {"ticker": "R12", "lots": int(0.14 * eq / px["R12"]), "avg_cost_pkr": 50.0}]
    cash = eq - sum(h["lots"] * px[h["ticker"]] for h in hold)
    p = build_portfolio(req(holdings=hold, cash_pkr=cash, new_cash_pkr=0), d, settings=wide)
    pair = p.diagnosis.pairs[0]
    assert (pair.a, pair.b) == ("R11", "R12") and pair.correlation > LEVELS["moderate"].max_correlation and pair.over_cap
    assert {f.code for h in p.holdings for f in h.flags} >= {"correlated_pair_over_cap"}
    m = cand(p, "minimal")
    assert {x.rule for x in m.trades} == {"P3_PAIR_CAP"} and {x.ticker for x in m.trades} == {"R11", "R12"}
    assert m.weights_after["R11"] + m.weights_after["R12"] <= LEVELS["moderate"].pair_max_weight + 1e-6
    assert not m.breaches_left


def even(data, tickers, share, equity=2_000_000):
    """Holdings of about `share` of `equity` each; the rest in cash."""
    px = {t: float(data.market.frames[t]["close"].iloc[-1]) for t in tickers}
    hold = [{"ticker": t, "lots": int(share * equity / px[t]), "avg_cost_pkr": 50.0} for t in tickers]
    return hold, round(equity - sum(h["lots"] * px[h["ticker"]] for h in hold), 2)


def test_holdings_above_the_band_are_trimmed_evenly_when_the_turnover_limit_allows(data, s):
    hold, cash = even(data, [f"R{i:02d}" for i in (1, 4, 8, 13, 17, 20, 22)], 0.12)
    r = req(holdings=hold, new_cash_pkr=0, cash_pkr=cash)
    first = build_portfolio(r, data, settings=Settings(_env_file=None, advisor_risk_bands=WIDE), counterfactual=False)
    assert not first.diagnosis.breaches
    vol = first.diagnosis.risk.volatility_pct
    tight = {lv: {"vol_low": 0.0, "vol_high": round(vol * 0.85, 2), "drawdown_low": 0.0, "drawdown_high": 500.0} for lv in LEVELS}
    st = Settings(_env_file=None, advisor_risk_bands=tight)
    p = build_portfolio(r, data, settings=st)
    assert p.diagnosis.band_label == "above"
    m = cand(p, "minimal")
    assert m.trades and {x.rule for x in m.trades} == {"P3_BAND_SCALE"} and m.band_label != "above"
    shares = {h["ticker"]: h["lots"] * data.lot_size(h["ticker"]).shares for h in hold}
    ks = {t: 1 - sold(m, t) / n for t, n in shares.items()}
    assert max(ks.values()) - min(ks.values()) < 0.02                   # the same share of every holding
    assert m.risk.volatility_pct <= st.advisor_starter_vol_retry_share * round(vol * 0.85, 2) + 1e-6
    lim = Settings(_env_file=None, advisor_risk_bands=tight, advisor_portfolio_turnover_max=0.05)
    q = build_portfolio(r, data, settings=lim)
    mq = cand(q, "minimal")
    assert not mq.trades and mq.band_label == "above" and "cannot bring the portfolio inside it" in mq.why and mq.not_recommended_reason


# --- balanced and goal-focused -------------------------------------------------------------------------------------------------------------
def test_a_confident_down_sells_half_in_balanced_and_all_in_goal_focused(data, wide):
    p, _ = debated(req(), data, wide, {"R10": V("down", t="R10")})
    n = 500 * data.lot_size("R10").shares
    lot = data.lot_size("R10").shares
    assert sold(cand(p, "balanced"), "R10") == (n // lot // 2) * lot
    assert sold(cand(p, "goal_focused"), "R10") == n
    for k in ("balanced", "goal_focused"):
        t = next(x for x in cand(p, k).trades if x.ticker == "R10")
        assert t.rule == "P3_DEBATE_SELL" and t.check == "debate_view"
        assert rid("R10") in cand(p, k).debate_ids


@pytest.mark.parametrize("view", [None, V("up", t="R10"), V("down", confidence=0.5, t="R10"), V("down", contested=True, t="R10"),
                                  V("down", abstained=True, t="R10"), V("down", composite=0.39, t="R10"), V("down", composite=None, t="R10"),
                                  V("hold", t="R10")])
def test_no_full_sale_without_a_confident_faithful_down_or_a_breach(data, wide, view):
    hv = {"R10": view} if view is not None else {}
    p, _ = debated(req(), data, wide, hv)
    n = 500 * data.lot_size("R10").shares
    for c in p.candidates:
        assert sold(c, "R10") < n and c.weights_after.get("R10", 0) > 0
        for x in c.trades:
            assert x.rule != "P3_DEBATE_SELL"
        for h in HOLD:
            held = h["lots"] * data.lot_size(h["ticker"]).shares
            assert sold(c, h["ticker"]) < held                          # nothing is sold in full: no breach, no confident down


def test_goal_focused_moves_a_small_part_out_of_holdings_that_fail_the_goal(data, wide):
    from app.advisor.scorecard import rank
    rk = rank(data.scorebook(END), "moderate", "stability", wide)
    failing = [e.ticker for e in rk.entries if not e.passed and e.ticker < "R25"][:2]
    hold = [{"ticker": t, "lots": 300, "avg_cost_pkr": 50.0} for t in failing] + [HOLD[1]]
    p, _ = debated(req(goal="stability", holdings=hold), data, wide)
    g, b = cand(p, "goal_focused"), cand(p, "balanced")
    share = wide.advisor_stock_move_share
    for t in failing:
        lot = data.lot_size(t).shares
        assert sold(g, t) == math.floor(300 * lot * share / lot) * lot and sold(b, t) == 0
        assert next(x for x in g.trades if x.ticker == t).rule == "P3_GOAL_MOVE"
        assert "fails_goal_filter" in {f.code for h in p.holdings if h.ticker == t for f in h.flags}


def test_buys_go_to_new_low_correlation_candidates_and_need_a_passing_debate(data, wide):
    code = build_portfolio(req(), data, settings=wide)
    assert code.status == "preliminary" and code.to_debate
    for c in code.candidates:
        assert not bought(c)                                             # nothing is bought before its debate
    assert all(p.reason.startswith("not yet fully checked") for c in code.candidates for p in c.pending_trades)
    p, _ = debated(req(), data, wide)
    assert p.status == "final" and not p.to_debate
    b, g = cand(p, "balanced"), cand(p, "goal_focused")
    assert 1 <= len(bought(b)) <= wide.advisor_portfolio_new_stocks["balanced"] and len(bought(g)) <= wide.advisor_portfolio_new_stocks["goal_focused"]
    mc = LEVELS["moderate"].max_correlation
    for c in (b, g):
        for d in c.destinations:
            if d.status == "checked":
                assert d.kind == "new" and d.ticker not in {h["ticker"] for h in HOLD}
                assert d.max_corr_with_holdings is None or d.max_corr_with_holdings <= mc
        for x in c.trades:
            if x.side == "buy":
                assert x.rule == "P3_BUY_DEBATE" and x.check == "debate_view" and x.value_pkr <= LEVELS["moderate"].max_weight * p.equity_pkr
    assert "P3_PROPORTIONS" in b.rules and ("minimum variance" in b.why.lower() or "inverse volatility" in b.why.lower())
    assert "fit-score-tilted" in g.why


@pytest.mark.parametrize("bad, words", [(V("down"), "final direction is down"), (V("up", contested=True), "contested"),
                                        (V("up", abstained=True), "abstained"), (V("up", composite=0.2), "below 0.4"),
                                        (V("up", composite=None), "no faithfulness composite")])
def test_a_destination_whose_debate_fails_is_never_bought_and_the_next_one_waits_for_its_debate(data, wide, bad, words):
    first = build_portfolio(req(), data, settings=wide, counterfactual=False)
    c0 = first.to_debate[0]
    views = {t: (bad if t == c0 else V("up", t=t)) for t in first.to_debate}
    p = build_portfolio(req(), data, views, wide)
    for c in p.candidates:
        assert c0 not in bought(c) and c0 not in {x.ticker for x in c.pending_trades}
        rej = [d for d in c.destinations if d.ticker == c0]
        assert not rej or (rej[0].status == "rejected" and words in rej[0].reason)
    assert c0 not in p.to_debate and p.to_debate                        # the next candidate now waits for its debate


def test_a_stock_that_cannot_be_debated_is_never_bought(wide):
    d = make_data(wide, n_debatable=6)                                    # only R00-R05 can be debated
    hold = [{"ticker": "R20", "lots": 300, "avg_cost_pkr": 50.0}, {"ticker": "R31", "lots": 300, "avg_cost_pkr": 50.0}]
    for goal in ("balanced", "growth", "stability"):
        for lv in ("conservative", "moderate", "aggressive"):
            p, _ = debated(req(holdings=hold, goal=goal, risk_level=lv, new_cash_pkr=2_000_000), d, wide)
            for c in p.candidates:
                assert bought(c) <= set(d.universe.tickers()) and {x.ticker for x in c.pending_trades} <= set(d.universe.tickers())
                assert all(x.ticker not in ("R20", "R31") for x in c.trades if x.side == "buy")
            assert set(p.to_debate) <= set(d.universe.tickers())


def test_holdings_are_added_to_when_the_level_has_no_room_for_a_new_stock(wide):
    d = make_data(wide)
    hold = [{"ticker": f"R{i:02d}", "lots": 200, "avg_cost_pkr": 50.0} for i in range(10, 19)]     # 9 holdings, moderate allows 8
    p, _ = debated(req(holdings=hold, new_cash_pkr=1_000_000), d, wide)
    for k in ("balanced", "goal_focused"):
        c = cand(p, k)
        assert all(x.kind == "add" for x in c.destinations) and bought(c) and bought(c) <= {h["ticker"] for h in hold}
        assert all(v <= LEVELS["moderate"].max_weight + 1e-6 for t, v in c.weights_after.items() if t != "CASH")
    assert any("more than the moderate level's 8" in n for n in p.notes)


# --- turnover, band, recommendation ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("limit", [0.02, 0.05, 0.10, 0.30])
def test_every_candidate_stays_under_the_turnover_limit(data, limit):
    st = Settings(_env_file=None, advisor_risk_bands=WIDE, advisor_portfolio_turnover_max=limit)
    for hv in ({}, {"R10": V("down", t="R10")}):
        p, _ = debated(req(new_cash_pkr=3_000_000), data, st, hv)
        for c in p.candidates:
            assert c.turnover_pkr <= limit * p.equity_pkr + 0.01 and c.turnover_pct <= 100 * limit + 1e-6
            assert c.turnover_pkr == pytest.approx(sum(x.value_pkr for x in c.trades), abs=0.02)
            assert c.turnover_limit_pct == pytest.approx(100 * limit)


def test_rule_fixes_larger_than_the_limit_are_cut_and_the_breach_left_is_said(data):
    st = Settings(_env_file=None, advisor_risk_bands=WIDE, advisor_portfolio_turnover_max=0.02)
    p = build_portfolio(req(), data, settings=st)
    m = cand(p, "minimal")
    assert m.trades and "reduced, not fully fixed" in m.why and any("R03 stays above" in b for b in m.breaches_left)


def test_a_candidate_above_the_band_is_never_recommended(data, s):
    p, _ = debated(req(), data, s)
    for c in p.candidates:
        if c.band_label == "above":
            assert not c.recommended and "above your risk band" in c.not_recommended_reason
    rec = [c for c in p.candidates if c.recommended]
    assert len(rec) <= 1 and (not rec or rec[0].band_label != "above")
    tiny = Settings(_env_file=None, advisor_risk_bands={lv: {"vol_low": 0.0, "vol_high": 0.5, "drawdown_low": 0.0, "drawdown_high": 0.5} for lv in LEVELS})
    q, _ = debated(req(), data, tiny)
    assert q.recommended is None and all(not c.recommended for c in q.candidates) and "not as advice" in q.recommendation_reason


def test_buys_that_push_the_portfolio_above_the_band_are_retried_smaller(data):
    hold = HOLD[1:]
    r = req(holdings=hold, new_cash_pkr=3_000_000)
    base = build_portfolio(r, data, settings=Settings(_env_file=None, advisor_risk_bands=WIDE), counterfactual=False)
    vol = base.diagnosis.risk.volatility_pct                             # mostly cash now; the buys add stocks, so risk rises
    band = {lv: {"vol_low": 0.0, "vol_high": round(vol * 1.3, 2), "drawdown_low": 0.0, "drawdown_high": 500.0} for lv in LEVELS}
    st = Settings(_env_file=None, advisor_risk_bands=band)
    p, _ = debated(r, data, st)
    retried = [c for c in p.candidates if c.band_retry is not None]
    assert retried
    for c in retried:
        assert "P3_BAND_RETRY" in c.rules
        if c.band_retry.used:
            assert c.band_label != "above" and 0 < c.band_retry.scale < 1
        else:
            assert c.band_label == "above" and not c.recommended


def test_the_recommendation_prefers_fewest_breaches_then_goal_fit(data, wide):
    p, _ = debated(req(), data, wide)
    rec = next(c for c in p.candidates if c.recommended)
    ok = [c for c in p.candidates if not c.not_recommended_reason]
    best = min(ok, key=lambda c: (len(c.breaches_left), -(c.fit_after or -1), c.turnover_pkr))
    assert rec.id == best.id == p.recommended and "ranking by rules, not a forecast" in p.recommendation_reason


def test_pending_trades_are_ranked_by_size_and_left_out_of_the_portfolio(data, wide):
    p = build_portfolio(req(), data, settings=wide)
    assert p.to_debate == sorted(p.trade_sizes, key=lambda t: (-p.trade_sizes[t], t))
    for c in p.candidates:
        for x in c.pending_trades:
            assert x.ticker not in c.weights_after and x.value_pkr > 0 and x.share_of_equity == pytest.approx(x.value_pkr / p.equity_pkr, abs=1e-6)
            assert p.trade_sizes[x.ticker] >= x.value_pkr
    assert any("Not yet fully checked" in w for w in p.warnings)
    assert "P3_RANK_TRADES" in {e.rule for e in p.trace}


# --- each candidate's numbers --------------------------------------------------------------------------------------------------------------
def test_each_candidate_shows_trades_fees_weights_band_range_and_ids(data, wide):
    p, views = debated(req(), data, wide, {"R10": V("down", t="R10")})
    for c in p.candidates:
        assert c.weights_before and c.weights_after and abs(sum(c.weights_after.values()) - 1) < 1e-4
        assert c.risk is not None and c.band_label in ("fits", "below") and c.outcomes is not None
        o = c.outcomes
        assert o.p10_pct <= o.median_pct <= o.p90_pct and 0 <= c.chance_of_loss <= 1 and "not a forecast" in o.note
        cash = round(p.cash_pkr + p.new_cash_pkr + sum(x.cash_effect_pkr for x in c.trades), 2)
        assert c.cash_after_pkr == pytest.approx(cash, abs=0.01)
        assert c.fees_pkr == pytest.approx(sum(x.fees.total_pkr for x in c.trades), abs=0.02)
        for x in c.trades:
            f = fees(x.side, x.shares, x.price_pkr, wide)
            assert x.fees.total_pkr == pytest.approx(f.total_pkr) and x.price_date == END and x.price_source == "synthetic (realistic)"
            assert x.shares % data.lot_size(x.ticker).shares == 0 and x.shares > 0
        traded = {x.ticker for x in c.trades}
        assert set(c.evidence_depth) >= traded
        assert all(f"{t}-SCORE-{END}" in c.scorecard_ids for t in traded)
        assert all(views[t].run_id in c.debate_ids for t in traded if t in views)
        assert set(c.rules) <= set(PORTFOLIO_RULES)


def test_outcomes_include_fees_and_the_horizon(data, wide):
    p = build_portfolio(req(horizon="under_1y"), data, settings=wide)
    q = build_portfolio(req(horizon="3y_plus"), data, settings=wide)
    assert cand(p, "minimal").outcomes.days_simulated == 125 and cand(q, "minimal").outcomes.days_simulated == 250
    assert "250 trading days are simulated" in cand(q, "minimal").outcomes.note


# --- determinism, look-ahead, risk override ----------------------------------------------------------------------------------------------
def test_the_same_inputs_give_the_same_plan(data, wide):
    a = build_portfolio(req(), data, settings=wide)
    b = build_portfolio(req(), data, settings=wide)
    assert a.model_dump() == b.model_dump()
    rev = make_data(wide, dict(reversed(list(realistic_frames(40, 600, seed=7).items()))))
    c = build_portfolio(req(), rev, settings=wide)
    assert [x.model_dump() for x in c.candidates] == [x.model_dump() for x in a.candidates] and c.to_debate == a.to_debate


def test_prices_after_as_of_change_nothing(data, wide):
    from datetime import date
    fr = realistic_frames(40, 600, seed=7)
    cut = date(2026, 11, 30)
    a = build_portfolio(req(as_of=cut), make_data(wide, fr), settings=wide)
    later = {t: f.assign(close=np.where(f["date"] > cut, f["close"] * 3, f["close"]),
                         volume=np.where(f["date"] > cut, 1, f["volume"])) for t, f in fr.items()}
    b = build_portfolio(req(as_of=cut), make_data(wide, later), settings=wide)
    assert a.model_dump() == b.model_dump()


def test_a_debate_view_dated_after_as_of_is_refused(data, wide):
    from datetime import date
    with pytest.raises(PortfolioInputError, match="look-ahead"):
        build_portfolio(req(as_of=date(2026, 12, 7)), data, {"R10": V("up", t="R10", as_of=END)}, wide)


def test_a_risk_override_changes_sizes_and_recomputes_no_scorecard(data, wide, monkeypatch):
    first = build_portfolio(req(), data, settings=wide)
    def boom(*a, **k):
        raise AssertionError("recomputed")
    monkeypatch.setattr(scorecard_mod, "compute_metrics", boom)
    monkeypatch.setattr(scorecard_mod, "percentile_ranks", boom)
    sizes = {}
    for lv in ("conservative", "moderate", "aggressive"):
        p, _ = debated(req(risk_level=lv), data, wide)
        sizes[lv] = (cand(p, "minimal").turnover_pkr, tuple(sorted((x.ticker, x.shares) for c in p.candidates for x in c.trades)))
    assert len(set(sizes.values())) == 3 and first.risk_level == "moderate"


# --- counterfactual, intake, input, wording ----------------------------------------------------------------------------------------------
def test_the_counterfactual_rebuilds_without_and_with_flipped_holding_debates(data, wide):
    p, _ = debated(req(), data, wide, {"R10": V("down", t="R10")})
    cf = p.counterfactual
    assert cf.debated_holdings == ["R10"] and cf.recommended == next(c.kind for c in p.candidates if c.recommended)
    assert cf.removed.case == "removed" and cf.flipped.case == "flipped"
    assert cf.depends_on_debate == (cf.removed.changed or cf.flipped.changed)
    q, _ = debated(req(), data, wide)
    assert q.counterfactual.debated_holdings == [] and not q.counterfactual.depends_on_debate and "No holding has a debate" in q.counterfactual.note


def test_missing_intake_fields_give_the_questions():
    assert missing_intake({"holdings": [], "cash_pkr": 0}) == ["risk_level", "goal", "horizon", "holdings_or_cash"]
    assert missing_intake({"risk_level": "Balanced", "goal": "growth", "horizon": "1_3y", "cash_pkr": 10}) == []
    assert missing_intake({"risk_level": "Balanced", "goal": "growth", "horizon": "1_3y", "holdings": [{"ticker": "OGDC", "lots": 0}]}) == ["holdings_or_cash"]
    qs = intake_questions(["goal", "horizon"])
    assert [q.field for q in qs] == ["goal", "horizon"] and "growth" in qs[0].options and "1_3y" in qs[1].options


@pytest.mark.parametrize("kw, words", [({"holdings": HOLD + [HOLD[0]]}, "repeated"),
                                       ({"holdings": [], "cash_pkr": 0, "new_cash_pkr": 0}, "nothing to review"),
                                       ({"risk_level": "reckless"}, "risk"), ({"goal": "lottery"}, "goal"), ({"review": "quick"}, "review")])
def test_bad_requests_are_refused(kw, words):
    with pytest.raises(ValidationError, match=words):
        req(**kw)


def test_data_problems_are_input_errors(data, wide):
    from datetime import date
    with pytest.raises(PortfolioInputError, match="not a trading day"):
        build_portfolio(req(as_of=date(2026, 12, 5)), data, settings=wide)
    with pytest.raises(PortfolioInputError, match="after the newest price"):
        build_portfolio(req(as_of=date(2026, 12, 31)), data, settings=wide)
    with pytest.raises(PortfolioInputError, match="no price"):
        build_portfolio(req(holdings=HOLD + [{"ticker": "NOPE", "lots": 1, "avg_cost_pkr": 1.0}]), data, settings=wide)


def test_warnings_rule_ids_and_no_banned_wording(data, wide):
    p, _ = debated(req(), data, wide, {"R10": V("down", t="R10")})
    assert p.ai_warning == NOTICE and p.some_picks_will_lose == SOME_PICKS_WILL_LOSE and NOTICE in p.warnings
    assert any("Some picks will lose" in w for w in p.warnings)
    assert {e.rule for e in p.trace} <= set(PORTFOLIO_RULES) and {"P3_HOLDINGS", "P3_T0", "P3_BAND", "P3_RECOMMEND", "P3_COUNTERFACTUAL"} <= {e.rule for e in p.trace}
    assert not banned_hits(p.model_dump_json())
    assert any("not modelled" in a.lower() or "not included" in a.lower() for a in p.assumptions)


# --- many holdings -------------------------------------------------------------------------------------------------------------------------
def test_fifty_holdings_need_no_more_trades_to_debate_than_five_and_stay_fast():
    st = Settings(_env_file=None, advisor_risk_bands=WIDE)
    fr = realistic_frames(80, 600, seed=7)
    d = make_data(st, fr, n_debatable=40)
    d.warm(END)
    five = [{"ticker": f"R{i:02d}", "lots": 300, "avg_cost_pkr": 50.0} for i in range(10, 15)]
    fifty = [{"ticker": f"R{i:02d}", "lots": 300, "avg_cost_pkr": 50.0} for i in range(10, 60)]
    out = {}
    for name, hold in (("five", five), ("fifty", fifty)):
        t0 = time.perf_counter()
        p = build_portfolio(req(holdings=hold, new_cash_pkr=5_000_000), d, settings=st)
        out[name] = (p, time.perf_counter() - t0)
    n5, n50 = len(out["five"][0].to_debate), len(out["fifty"][0].to_debate)
    most = max(st.advisor_portfolio_new_stocks.values())
    assert 1 <= n5 <= most and 1 <= n50 <= most
    assert len(out["fifty"][0].holdings) == 50 and out["fifty"][1] < 20                   # seconds, generous for a slow laptop
