"""Advisor build plan B4a: Q2 Analysis as an advisor, as pure code (app/advisor/stock.py, docs/advisor/advisor-stock.md, D50).
Synthetic prices only (tests/advisor_fixtures.py: 40 stocks, R00-R24 debatable); no network, no model, no database. Debate views are given by
the test, as the B4b service gives them after the debates."""

import hashlib
import math
from datetime import date

import pytest
from pydantic import ValidationError

import app.advisor.scorecard as scorecard_mod
from app.advisor.data import AdvisorData
from app.advisor.stock import ROW_OPTIONS, build_stock, flipped, full_sale_allowed, row_of
from app.advisor.stock_schemas import STOCK_RULES, StockInputError, StockRequest
from app.advisor.starter_schemas import DebateView
from app.core.config import Settings
from app.portfolio.fees import fees
from app.portfolio.market import MarketData
from app.portfolio.risk import LEVELS
from app.portfolio.schemas import NOTICE
from app.portfolio.wording import banned_hits
from tests.advisor_fixtures import END, realistic_frames, realistic_universe

X = "R03"
HOLD = [{"ticker": "R03", "lots": 800, "avg_cost_pkr": 100.0}, {"ticker": "R10", "lots": 500, "avg_cost_pkr": 50.0},
        {"ticker": "R30", "lots": 300, "avg_cost_pkr": 80.0}]
WIDE = {lv: {"vol_low": 0.0, "vol_high": 500.0, "drawdown_low": 0.0, "drawdown_high": 500.0} for lv in LEVELS}


def make_data(s: Settings, frames=None) -> AdvisorData:
    fr = frames if frames is not None else realistic_frames(40, 600, seed=7)
    return AdvisorData(MarketData(fr, "synthetic (realistic)", s), [], s, "synthetic", realistic_universe(fr), sorted(fr))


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
    """Risk bands so wide that no portfolio is above: the option mechanics are tested without the band deciding."""
    return Settings(_env_file=None, advisor_risk_bands=WIDE)


def req(**kw) -> StockRequest:
    base = dict(ticker=X, as_of=END, horizon="1_3y", risk_level="moderate", goal="balanced", holdings=HOLD, cash_pkr=50_000, new_cash_pkr=100_000)
    base.update(kw)
    return StockRequest(**base)


def rid(t: str) -> str:
    return hashlib.md5(t.encode()).hexdigest()


def V(direction="up", confidence=0.8, composite=0.7, contested=False, abstained=False, t="X", as_of=END) -> DebateView:
    return DebateView(direction=direction, confidence=confidence, composite=composite, contested=contested, abstained=abstained, run_id=rid(t), as_of=as_of)


def debated(r: StockRequest, data, s, x_view=None, cand=None):
    """The plan after the debates: the candidates in to_debate get `cand(t)` (default: a passing up view), the stock gets x_view."""
    first = build_stock(r, data, settings=s, counterfactual=False)
    views = {t: (cand(t) if cand else V("up", t=t)) for t in first.to_debate if t != r.ticker}
    if x_view is not None:
        views[r.ticker] = x_view
    return build_stock(r, data, views, s), views


def kinds(plan) -> list[str]:
    return [o.kind for o in plan.options]


def opt(plan, kind):
    return next(o for o in plan.options if o.kind == kind)


# --- the row of the rules table -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("view, row, words", [
    (None, "weak", "no debate yet"),
    (V("down"), "down_confident", "says down with confidence 0.80"),
    (V("up"), "up_confident", "says up with confidence 0.80"),
    (V("down", confidence=0.5), "weak", "confidence 0.50 is below 0.6"),
    (V("up", confidence=0.59), "weak", "confidence 0.59 is below 0.6"),
    (V("down", contested=True), "weak", "contested"),
    (V("down", abstained=True), "weak", "abstained"),
    (V("down", composite=0.39), "weak", "composite 0.39 is below 0.4"),
    (V("down", composite=None), "weak", "no faithfulness composite"),
    (V("hold"), "weak", "says hold")])
def test_the_row_follows_the_debate_view(view, row, words, s):
    r, why = row_of(view, s)
    assert r == row and words in why


def test_flip_swaps_up_and_down_and_leaves_hold():
    assert flipped(V("up")).direction == "down" and flipped(V("down")).direction == "up" and flipped(V("hold")).direction == "hold"


# --- each row of the table --------------------------------------------------------------------------------------------------------------
def test_down_confident_offers_exit_and_split_sell_half_and_keep_with_a_stop(data, wide):
    p, views = debated(req(), data, wide, V("down", t=X))
    assert p.status == "final" and p.debate.row == "down_confident" and kinds(p) == list(ROW_OPTIONS["down_confident"])
    assert all(o.available and not o.waiting_for for o in p.options)
    ex = opt(p, "exit_split")
    sells = [t for t in ex.trades if t.side == "sell"]
    buys = [t for t in ex.trades if t.side == "buy"]
    held = 800 * data.lot_size(X).shares
    assert len(sells) == 1 and sells[0].ticker == X and sells[0].shares == held
    offered = [c.ticker for c in p.candidates if c.status == "offered"]
    assert len(offered) == 2 and {b.ticker for b in buys} == set(offered)
    half = opt(p, "sell_half_move")
    assert [t.shares for t in half.trades if t.side == "sell"] == [held // 2] and [t.ticker for t in half.trades if t.side == "buy"] == offered[:1]
    st = data.as_of_view(END).state(X, 250)
    stop = opt(p, "keep_stop").stop
    assert opt(p, "keep_stop").trades == [] and stop.atr_mult == LEVELS["moderate"].stop_atr_mult
    assert stop.stop_price_pkr == pytest.approx(st.close - stop.atr_mult * st.atr_14, abs=0.01) and stop.price_date == END
    assert all(set(o.debate_ids) >= {views[X].run_id} for o in p.options)
    assert set(ex.debate_ids) == {views[X].run_id} | {views[t].run_id for t in offered}


def test_weak_offers_keep_trim_to_cap_and_move_a_small_part(data, wide):
    p, _ = debated(req(), data, wide, None)
    assert p.debate.row == "weak" and kinds(p) == list(ROW_OPTIONS["weak"]) and p.to_debate == [X]
    keep, trim, move = (opt(p, k) for k in ROW_OPTIONS["weak"])
    assert keep.trades == [] and keep.available
    cap = LEVELS["moderate"].max_weight
    x_after = trim.weights_after[X]
    assert trim.trades[0].side == "sell" and trim.trades[0].ticker == X and x_after <= cap + 1e-6
    lot, price = data.lot_size(X).shares, trim.trades[0].price_pkr
    assert (800 * lot - trim.trades[0].shares + lot) * price > cap * p.equity_pkr        # one lot fewer would stay over the cap
    sold = next(t for t in move.trades if t.side == "sell")
    assert sold.shares == math.floor(800 * lot * wide.advisor_stock_move_share / lot) * lot
    dests = [c for c in p.candidates if c.status == "offered"]
    least = min(dests, key=lambda c: (c.max_corr_with_holdings or 0.0, c.ticker)).ticker
    assert [t.ticker for t in move.trades if t.side == "buy"] == [least]


def test_up_confident_offers_keep_and_add_to_the_cap_and_trim_when_over_it(data, wide):
    p, _ = debated(req(), data, wide, V("up", t=X))
    assert p.debate.row == "up_confident" and kinds(p) == ["keep", "trim_to_cap", "add_to_cap"]
    assert not opt(p, "add_to_cap").available and "already at or above" in opt(p, "add_to_cap").not_available_reason
    small = req(holdings=[{**HOLD[0], "lots": 50}] + HOLD[1:])
    q, _ = debated(small, data, wide, V("up", t=X))
    assert kinds(q) == list(ROW_OPTIONS["up_confident"])
    add = opt(q, "add_to_cap")
    assert add.available and [(t.ticker, t.side) for t in add.trades] == [(X, "buy")]
    lv = LEVELS["moderate"]
    assert add.weights_after[X] <= lv.max_weight + 1e-6
    assert add.cash_after_pkr >= lv.cash_reserve * q.equity_pkr - 0.01                  # the reserve is kept


def test_a_stock_you_do_not_hold(data, wide):
    r = req(ticker="R05")
    down, _ = debated(r, data, wide, V("down", t="R05"))
    assert [o.kind for o in down.options if o.available] == ["keep"]
    assert all("you do not hold R05" in o.not_available_reason for o in down.options if not o.available)
    up, _ = debated(r, data, wide, V("up", t="R05"))
    add = opt(up, "add_to_cap")
    assert add.available and add.trades[0].ticker == "R05" and add.trades[0].side == "buy"
    assert add.trades[0].value_pkr <= LEVELS["moderate"].max_weight * up.equity_pkr


# --- do no harm ---------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("view", [None, V("up"), V("hold"), V("down", confidence=0.5), V("down", contested=True), V("down", abstained=True),
                                  V("down", composite=0.2)])
def test_no_full_sale_without_a_confident_faithful_down_or_a_rule_breach(view, data, wide):
    p, _ = debated(req(), data, wide, view)
    assert not p.position.breaches
    assert not {"exit_split", "exit_breach"} & set(kinds(p))
    assert all(sum(t.shares for t in o.trades if t.side == "sell") < 800 * data.lot_size(X).shares for o in p.options)
    assert not full_sale_allowed(p.debate.row, [])


def test_a_rule_breach_allows_a_full_exit_in_the_other_rows(data, wide):
    r = req(ticker="R10", risk_level="conservative")                     # R10's 20-day median traded value is under the conservative minimum
    p, _ = debated(r, data, wide, None)
    assert p.position.breaches and "below the conservative minimum" in p.position.breaches[0]
    ex = opt(p, "exit_breach")
    assert ex.available and "Q2_BREACH" in ex.rules and [t.shares for t in ex.trades if t.side == "sell"] == [500 * data.lot_size("R10").shares]
    assert full_sale_allowed("weak", p.position.breaches)


@pytest.mark.parametrize("bad, words", [(dict(direction="down"), "final direction is down"), (dict(contested=True), "contested"),
                                        (dict(abstained=True), "abstained"), (dict(composite=0.3), "composite 0.30 is below 0.4"),
                                        (dict(composite=None), "no faithfulness composite")])
def test_a_candidate_is_offered_only_when_its_debate_passes(bad, words, data, wide):
    first = build_stock(req(), data, settings=wide, counterfactual=False)
    c0 = first.to_debate[1]
    p, _ = debated(req(), data, wide, V("down", t=X), cand=lambda t: V(**{"t": t, **bad}) if t == c0 else V("up", t=t))
    rej = next(c for c in p.candidates if c.ticker == c0)
    assert rej.status == "rejected" and words in rej.reason
    for o in p.options:
        assert c0 not in {t.ticker for t in o.trades}
    assert p.to_debate                                                    # the next candidate is now needed: it waits for its debate
    assert all(c.status != "offered" or c.debate is not None for c in p.candidates)


def test_candidates_are_screened_not_held_debatable_and_not_too_correlated(data, wide):
    p, _ = debated(req(), data, wide, V("down", t=X))
    held = {h["ticker"] for h in HOLD}
    mc = LEVELS["moderate"].max_correlation
    assert p.candidates and all(c.ticker not in held for c in p.candidates)
    assert len(p.candidates) <= wide.advisor_stock_candidates
    assert all(c.max_corr_with_holdings is None or c.max_corr_with_holdings <= mc for c in p.candidates)
    assert all(c.status == "not_debatable" for c in p.candidates if not c.can_debate)
    assert sum(c.status == "offered" for c in p.candidates) <= wide.advisor_stock_destinations
    assert [c.rank for c in p.candidates] == list(range(1, len(p.candidates) + 1))
    first = sorted(p.candidates, key=lambda c: c.rank)
    assert [c.fit_score for c in first] == sorted((c.fit_score for c in first), reverse=True)
    assert all(c.can_debate for c in p.candidates)                       # D51: debatable stocks are kept before the top N by default


def test_debatable_first_is_the_default_and_false_restores_the_literal_order(data, wide):
    assert Settings(_env_file=None).advisor_stock_debatable_first is True        # D51
    p, _ = debated(req(), data, wide, V("down", t=X))
    assert p.candidates and all(c.can_debate for c in p.candidates)
    assert "Q2_CAND_DEBATABLE" in p.exclusions_count                    # non-debatable stocks were filtered before the top 5
    lit = wide.model_copy(update={"advisor_stock_debatable_first": False})
    q, _ = debated(req(), data, lit, V("down", t=X))
    assert "Q2_CAND_DEBATABLE" not in q.exclusions_count
    assert [c.fit_score for c in q.candidates] == sorted((c.fit_score for c in q.candidates), reverse=True)
    assert all(c.status == "not_debatable" for c in q.candidates if not c.can_debate)


def test_an_option_waiting_for_a_debate_or_above_the_band_is_never_recommended(data, s, wide):
    code = build_stock(req(), data, settings=wide)                       # the code answer: no debate at all
    assert code.status == "preliminary" and X in code.to_debate
    move = opt(code, "move_to_candidate")
    assert move.waiting_for and not move.recommended and "Waiting for the full check" in move.why
    assert code.recommended and opt(code, "keep").available
    real = build_stock(req(), data, settings=s)                          # default bands: this synthetic portfolio is above its band
    assert all(o.band_label == "above" for o in real.options if o.available and o.risk is not None)
    assert real.recommended is None and "lowest risk" in real.recommendation_reason and "not as advice" in real.recommendation_reason


def test_a_buying_option_above_the_band_is_retried_with_smaller_buys(data, s):
    p, _ = debated(req(), data, s, V("down", t=X))
    retried = [o for o in p.options if o.band_retry is not None]
    assert retried
    for o in retried:
        assert "Q2_BAND_RETRY" in o.rules
        if o.band_retry.used:
            assert o.band_label != "above" and 0 < o.band_retry.scale < 1
        else:
            assert o.band_label == "above" and not o.recommended
    assert all(not o.recommended for o in p.options if o.band_label == "above")


# --- money ----------------------------------------------------------------------------------------------------------------------------------
def test_trades_are_whole_lots_with_fees_and_cash_is_exact(data, wide):
    p, _ = debated(req(), data, wide, V("down", t=X))
    cash0 = round((50_000 + 100_000) * 100)
    for o in (x for x in p.options if x.available):
        for t in o.trades:
            f = fees(t.side, t.shares, t.price_pkr, wide)
            assert t.shares % data.lot_size(t.ticker).shares == 0 and t.fees == f and t.price_date == END
            assert t.price_source == "synthetic (realistic)"
            v = round(t.shares * t.price_pkr * 100)
            assert round(t.cash_effect_pkr * 100) == (v - round(f.total_pkr * 100) if t.side == "sell" else -(v + round(f.total_pkr * 100)))
        assert round(o.cash_after_pkr * 100) == cash0 + sum(round(t.cash_effect_pkr * 100) for t in o.trades)
        assert o.fees_pkr == pytest.approx(sum(t.fees.total_pkr for t in o.trades), abs=0.005)
        if o.kind in ("exit_split", "sell_half_move", "move_to_candidate"):
            assert o.cash_after_pkr >= 150_000 - 0.005                    # only the sale's proceeds are invested
        cap = LEVELS["moderate"].max_weight * p.equity_pkr
        for t in o.trades:
            if t.side == "buy" and t.ticker != X:
                assert t.value_pkr <= cap + 0.01


def test_exit_and_split_uses_minimum_variance_proportions(data, wide):
    p, _ = debated(req(), data, wide, V("down", t=X))
    ex = opt(p, "exit_split")
    assert "minimum variance" in ex.why or "inverse volatility" in ex.why
    proceeds = next(t for t in ex.trades if t.side == "sell").cash_effect_pkr
    for b in (t for t in ex.trades if t.side == "buy"):
        assert b.value_pkr + b.fees.total_pkr <= proceeds                 # each destination gets a part of the proceeds only


def test_outcomes_and_chance_of_loss_are_shown_with_fees(data, wide):
    p, _ = debated(req(), data, wide, V("down", t=X))
    for o in (x for x in p.options if x.available):
        out = o.outcomes
        assert out is not None and out.p10_pct <= out.median_pct <= out.p90_pct and o.chance_of_loss == out.share_loss
        assert "fees" in out.note and "not a forecast" in out.note and out.last_date <= END
        assert o.risk.band["label"] == o.band_label and o.risk.last_date <= END


# --- the recommendation and the counterfactual --------------------------------------------------------------------------------------------
def test_the_recommendation_follows_the_rules_and_the_counterfactual_says_if_the_debate_mattered(data, wide):
    p, views = debated(req(), data, wide, V("down", t=X))
    rec = next(o for o in p.options if o.recommended)
    assert p.recommended == rec.id and rec.available and not rec.waiting_for and rec.band_label != "above"
    ok = [o for o in p.options if o.available and not o.waiting_for and o.band_label != "above"]
    assert not rec.leaves_cap_breach or all(o.leaves_cap_breach for o in ok)
    cf = p.counterfactual
    assert cf.recommended == rec.kind and cf.removed.row == "weak" and cf.flipped.row == "up_confident"
    assert cf.removed.changed == (cf.removed.recommended != rec.kind) and cf.depends_on_debate == (cf.removed.changed or cf.flipped.changed)
    assert cf.flipped.view.direction == "up" and cf.removed.view is None
    none, _ = debated(req(), data, wide, None)
    assert not none.counterfactual.depends_on_debate and "no debate yet" in none.counterfactual.note


# --- determinism, no look-ahead, risk override ---------------------------------------------------------------------------------------------
def test_the_same_inputs_give_the_same_plan_and_views_change_the_id(data, wide):
    a = build_stock(req(), data, settings=wide)
    b = build_stock(req(), data, settings=wide)
    assert a == b
    c = build_stock(req(), data, {X: V("down", t=X)}, wide)
    assert c.plan_id != a.plan_id


def test_prices_after_as_of_change_nothing_and_a_later_view_is_refused(wide):
    s = Settings(_env_file=None, advisor_risk_bands=WIDE)
    fr = realistic_frames(40, 600, seed=7)
    as_of = fr["R00"]["date"].iloc[-11]
    later = {t: f.copy() for t, f in fr.items()}
    for f in later.values():
        f.loc[f["date"] > as_of, ["open", "high", "low", "close"]] *= 3.0
    r = req(as_of=as_of)
    a = build_stock(r, make_data(s, fr), {X: V("down", t=X, as_of=as_of)}, s)
    b = build_stock(r, make_data(s, later), {X: V("down", t=X, as_of=as_of)}, s)
    assert a == b and all(t.price_date <= as_of for o in a.options for t in o.trades)
    with pytest.raises(StockInputError, match="look-ahead"):
        build_stock(r, make_data(s, fr), {X: V("down", t=X, as_of=END)}, s)


def test_a_risk_override_changes_sizes_and_recomputes_no_scorecard(data, wide, monkeypatch):
    views = None
    sizes = {}
    for lv in ("conservative", "moderate", "aggressive"):
        p, v = debated(req(risk_level=lv), data, wide, None)
        views = views or v
        sizes[lv] = opt(p, "trim_to_cap").trades[0].shares
    assert sizes["conservative"] > sizes["moderate"] > sizes["aggressive"]           # a higher cap sells less

    def boom(*a, **k):
        raise AssertionError("recomputed")

    monkeypatch.setattr(scorecard_mod, "compute_metrics", boom)
    monkeypatch.setattr(scorecard_mod, "percentile_ranks", boom)
    for lv in ("conservative", "aggressive"):
        for goal in ("growth", "stability"):
            build_stock(req(risk_level=lv, goal=goal), data, settings=wide)


# --- input, warnings, isolation -----------------------------------------------------------------------------------------------------------
def test_bad_input(data, wide):
    with pytest.raises(ValidationError, match="repeated"):
        req(holdings=HOLD + [HOLD[0]])
    with pytest.raises(ValidationError, match="nothing to advise on"):
        req(holdings=[], cash_pkr=0, new_cash_pkr=0)
    with pytest.raises(ValidationError):
        req(risk_level="reckless")
    with pytest.raises(StockInputError, match="cannot be valued"):
        build_stock(req(holdings=HOLD + [{"ticker": "ZZZZ", "lots": 1, "avg_cost_pkr": 10}]), data, settings=wide)
    with pytest.raises(StockInputError, match="after the newest price"):
        build_stock(req(as_of=date(2026, 12, 31)), data, settings=wide)
    with pytest.raises(StockInputError, match="not a trading day"):
        build_stock(req(as_of=date(2026, 12, 5)), data, settings=wide)


def test_a_stock_that_cannot_be_debated_is_never_waited_for(data, wide):
    p = build_stock(req(ticker="R35"), data, settings=wide)
    assert "R35" not in p.to_debate and not p.position.can_debate and "not debatable" in p.debate.reason


def test_warnings_rules_and_no_banned_wording(data, wide):
    p, _ = debated(req(), data, wide, V("down", t=X))
    assert p.ai_warning == NOTICE and "Some picks will lose" in p.some_picks_will_lose and not banned_hits(p.model_dump(mode="json"))
    assert all(e.rule in STOCK_RULES for e in p.trace)
    assert all(r in STOCK_RULES for o in p.options for r in o.rules)
    assert any("Capital-gains tax is not modelled" in a for a in p.assumptions)
    involved = {X} | {t.ticker for o in p.options for t in o.trades}
    for o in p.options:
        assert set(o.evidence_depth) <= involved | {c.ticker for c in p.candidates}
        assert all(i.endswith(f"-SCORE-{END.isoformat()}") for i in o.scorecard_ids)
    assert all(h.price_date <= END and h.price_source == "synthetic (realistic)" for h in p.holdings)
