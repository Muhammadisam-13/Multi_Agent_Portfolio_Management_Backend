"""Advisor build plan B3a: the starter portfolio as pure code (app/advisor/starter.py, docs/advisor/advisor-starter.md, D47).
Synthetic prices only; no network, no model, no database. A custom Universe sets which stocks are debatable, so every test knows the pick set."""

from datetime import date

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

import app.advisor.scorecard as scorecard_mod
from app.advisor.data import AdvisorData
from app.advisor.riskband import band_label
from app.advisor.starter import _Cand, _Planner, build_starter, debate_problem, validate_horizon_days
from app.advisor.starter_schemas import AI_WARNING, RULES, SOME_PICKS_WILL_LOSE, DebateView, StarterInputError, StarterRequest
from app.core.config import Settings
from app.data.tickers import IndexInfo, TickerInfo, Universe
from app.portfolio.fees import fees
from app.portfolio.market import MarketData
from app.portfolio.risk import LEVELS
from app.portfolio.schemas import NOTICE
from app.portfolio.wording import banned_hits
from tests.portfolio_helpers import frame

END = date(2026, 12, 8)
N_DAYS = 400
DEBATABLE = tuple(f"D{i:02d}" for i in range(1, 11))          # 10 debatable stocks
FILLER = tuple(f"F{i:02d}" for i in range(1, 16))             # 15 stocks that cannot be debated (they shape the percentiles and the proxy)


def universe(tickers=DEBATABLE) -> Universe:
    return Universe(tuple(TickerInfo(t, f"{t} Company Limited", (f"{t} Company Limited",), "Test sector") for t in tickers),
                    (IndexInfo("KSE100", "KSE-100", "benchmark"),))


def base_frames(end: date = END, n: int = N_DAYS) -> dict[str, pd.DataFrame]:
    fr = {}
    for i, t in enumerate(DEBATABLE):
        fr[t] = frame(100 + i, n=n, end=end, start=80 + 15 * i, vol=0.009 + 0.0007 * i, volume=2_000_000)
    for i, t in enumerate(FILLER):
        fr[t] = frame(300 + i, n=n, end=end, start=60 + 7 * i, vol=0.010 + 0.001 * (i % 6), volume=1_500_000)
    return fr


def make_data(s: Settings, fr: dict | None = None, uni: Universe | None = None) -> AdvisorData:
    return AdvisorData(MarketData(fr if fr is not None else base_frames(), "synthetic", s), [], s, universe=uni or universe())


def req(**kw) -> StarterRequest:
    base = dict(amount_pkr=1_000_000, risk_level="moderate", goal="balanced", horizon="1_3y", experience="intermediate", as_of=END)
    base.update(kw)
    return StarterRequest(**base)


@pytest.fixture
def s():
    return Settings(_env_file=None)


@pytest.fixture
def data(s):
    return make_data(s)


def good(run="r1") -> DebateView:
    return DebateView(direction="up", confidence=0.7, composite=0.8, run_id=run, as_of=END)


def paisa(x: float) -> int:
    return int(round(x * 100))


# --- basic shape, warnings, determinism --------------------------------------------------------------------------------------------------
def test_plan_has_picks_warnings_and_every_number_dated(data):
    p = build_starter(req(), data)
    assert p.picks and p.status == "preliminary" and not p.final
    assert p.ai_warning == AI_WARNING == NOTICE and p.some_picks_will_lose == SOME_PICKS_WILL_LOSE and "Some picks will lose" in SOME_PICKS_WILL_LOSE
    for x in p.picks:
        assert x.price_date == END and x.price_source == "synthetic" and x.lot_size_status == "assumed"
        assert x.why.scorecard_id == f"{x.ticker}-SCORE-{END.isoformat()}" and "R2_RANK" in x.why.rules
        assert x.evidence_depth == "prices_only" and x.status == "not_yet_debated"
    assert p.risk.last_date == END and p.risk.source == "computed from synthetic"
    assert p.outcomes.last_date == END and p.outcomes.source == "computed from synthetic"
    assert any("TO CONFIRM" in a for a in p.assumptions) and any("assumed" in a for a in p.assumptions)
    assert {"income", "quality", "value", "beta", "sector", "shariah"} <= {n["family"] for n in p.not_scored}
    assert not banned_hits(p.model_dump(mode="json"))


def test_every_trace_rule_id_is_known_and_the_main_rules_appear(data):
    p = build_starter(req(experience="beginner", monthly_topup=30_000), data, {t: good() for t in DEBATABLE[:2]})
    ids = [e.rule for e in p.trace]
    assert set(ids) <= set(RULES)
    for r in ("R1_UNIVERSE", "R1_STALE", "R1_LIQUIDITY", "R1_GOAL_FILTER", "R1_DEBATABLE", "R2_RANK", "R2_CORRELATION", "R2_GROUP_CAP",
              "R3_POSITIONS", "R4_CASH_RESERVE", "R4_WEIGHTS", "R4_WEIGHT_CAP", "R4_LOTS", "R5_BEGINNER_TIEBREAK", "R5_TRANCHES", "R5_TOPUP",
              "R6_NOT_DEBATED", "R6_DEBATED", "R7_RISK_BAND", "R7_OUTCOMES", "R7_VARIANTS"):
        assert r in ids, r


def test_same_inputs_give_the_same_plan(s):
    a = build_starter(req(experience="beginner", monthly_topup=10_000), make_data(s))
    fr = base_frames()
    b = build_starter(req(experience="beginner", monthly_topup=10_000), make_data(s, dict(reversed(list(fr.items())))))
    assert a.model_dump(mode="json") == b.model_dump(mode="json")
    c = build_starter(req(experience="beginner", monthly_topup=10_000), make_data(s))
    assert c.plan_id == a.plan_id


def test_plan_id_changes_with_the_inputs(data, s):
    a = build_starter(req(), data, variants=False)
    assert build_starter(req(amount_pkr=900_000), data, variants=False).plan_id != a.plan_id
    s2 = Settings(_env_file=None, advisor_starter_min_position_pkr=30_000)
    assert build_starter(req(), make_data(s2), variants=False).plan_id != a.plan_id


# --- rule 1: candidates --------------------------------------------------------------------------------------------------------------------
def test_no_pick_outside_the_debatable_set_and_the_rest_listed_as_not_debated(data):
    for level in LEVELS:
        for goal in ("preserve", "growth", "stability", "balanced", "income"):
            p = build_starter(req(risk_level=level, goal=goal), data)
            assert {x.ticker for x in p.picks} <= set(DEBATABLE)
            assert all(n.ticker in FILLER and "not debated" in n.label for n in p.scored_not_debated)
            for v in p.variants.values():
                assert {x.ticker for x in v.picks} <= set(DEBATABLE)


def test_short_history_stocks_are_never_picked(s):
    fr = base_frames()
    fr["D01"] = frame(1, n=200, end=END, start=100, vol=0.005, volume=5_000_000)     # calm and liquid, but only 200 days
    p = build_starter(req(risk_level="aggressive"), make_data(s, fr))
    assert "D01" not in {x.ticker for x in p.picks}
    ex = {e.ticker: e for e in p.exclusions}
    assert ex["D01"].rule == "R1_UNIVERSE" and "200 trading days" in ex["D01"].reason


def _with(fr: dict, t: str, f: pd.DataFrame) -> dict:
    out = dict(fr)
    out[t] = f
    return out


def test_hard_screens_each_remove_a_stock_with_its_rule(s):
    fr = base_frames()
    stale = frame(201, n=N_DAYS, end=date(2026, 12, 3), start=100)                     # last price 5 days before as_of
    limit = frame(202, n=N_DAYS, end=END, start=100)
    limit.loc[len(limit) - 1, "close"] = round(limit["close"].iloc[-2] * 1.095, 2)       # closed 9.5 % up: near the 10 % limit
    limit.loc[len(limit) - 1, "high"] = max(limit["high"].iloc[-1], limit["close"].iloc[-1])
    brk = frame(203, n=N_DAYS, end=END, start=200)
    k = len(brk) - 100
    for c in ("open", "high", "low", "close"):
        brk.loc[k:, c] = (brk.loc[k:, c] / 2).round(2)                                    # a 2-for-1 split 100 days ago
    illiquid = frame(204, n=N_DAYS, end=END, start=100, volume=100_000)                  # about PKR 10 million a day
    cheap = frame(205, n=N_DAYS, end=END, start=3.0, vol=0.005, volume=60_000_000)       # PKR 3: the per-share minimum commission
    for t, f in (("D01", stale), ("D02", limit), ("D03", brk), ("D04", illiquid), ("D05", cheap)):
        fr = _with(fr, t, f)
    p = build_starter(req(avoid=["d06"]), make_data(s, fr))
    ex = {e.ticker: e for e in p.exclusions}
    assert ex["D01"].rule == "R1_STALE" and "2026-12-03" in ex["D01"].reason
    assert ex["D02"].rule == "R1_LIMIT"
    assert "R1_BREAK" in ex["D03"].rules
    assert ex["D04"].rule == "R1_LIQUIDITY" and "50,000,000" in ex["D04"].reason
    assert ex["D05"].rule == "R1_FEES"
    assert ex["D06"].rule == "R1_AVOID"
    assert not {"D01", "D02", "D03", "D04", "D05", "D06"} & {x.ticker for x in p.picks}


def test_order_too_large_for_the_daily_traded_value(s):
    fr = _with(base_frames(), "D01", frame(206, n=N_DAYS, end=END, start=100, volume=700_000))     # about PKR 70 million a day
    p = build_starter(req(amount_pkr=30_000_000), make_data(s, fr))                                    # orders up to PKR 4.5 million
    ex = {e.ticker: e for e in p.exclusions}
    assert ex["D01"].rule == "R1_ORDER_SIZE" and "D01" not in {x.ticker for x in p.picks}


def test_liquidity_minimum_follows_the_risk_level(s):
    fr = _with(base_frames(), "D01", frame(207, n=N_DAYS, end=END, start=100, volume=700_000))     # about PKR 70 million: < 100 m, >= 50 m
    d = make_data(s, fr)
    cons = {e.ticker: e for e in build_starter(req(risk_level="conservative"), d, variants=False).exclusions}
    mod = {e.ticker: e for e in build_starter(req(risk_level="moderate"), d, variants=False).exclusions}
    assert cons["D01"].rule == "R1_LIQUIDITY" and "D01" not in mod


def test_goal_filter_removes_the_volatile_stocks_for_stability(s):
    fr = _with(base_frames(), "D01", frame(208, n=N_DAYS, end=END, start=100, vol=0.025, volume=5_000_000))
    p = build_starter(req(risk_level="conservative", goal="stability"), make_data(s, fr))
    ex = {e.ticker: e for e in p.exclusions}
    assert ex["D01"].rule == "R1_GOAL_FILTER" and "D01" not in {x.ticker for x in p.picks}


# --- rule 2: correlation and group caps ----------------------------------------------------------------------------------------------------
def _factor_frame(seed: int, f: np.ndarray, w: float, start: float, volume: float = 4_000_000, vol: float = 0.01) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    r = w * f + np.sqrt(max(0.0, 1 - w * w)) * rng.normal(0, vol, len(f))
    days = list(pd.bdate_range(end=END, periods=len(f)).date)
    close = start * np.cumprod(1 + r)
    prev = np.concatenate([[start], close[:-1]])
    return pd.DataFrame({"date": days, "open": prev.round(2), "high": (np.maximum(prev, close) * 1.002).round(2),
                         "low": (np.minimum(prev, close) * 0.998).round(2), "close": close.round(2), "volume": np.full(len(f), volume)})


def test_correlation_cap_skips_a_twin_of_a_pick(s):
    f = np.random.default_rng(7).normal(0, 0.01, N_DAYS)
    fr = base_frames()
    fr["D01"] = _factor_frame(11, f, 0.97, 100, volume=9_000_000)
    fr["D02"] = _factor_frame(12, f, 0.97, 120, volume=9_000_000)                     # correlation with D01 about 0.94 > 0.7
    p = build_starter(req(), make_data(s, fr))
    picked = {x.ticker for x in p.picks}
    assert len({"D01", "D02"} & picked) == 1
    skip = next(k for k in p.skips if k.ticker in ("D01", "D02"))
    assert skip.rule == "R2_CORRELATION" and "above 0.7" in skip.reason and "2026-12-08" in skip.reason
    for x in p.picks:
        assert x.max_corr_with_picks is None or x.max_corr_with_picks <= LEVELS["moderate"].max_correlation


def test_group_cap_allows_at_most_two_per_proxy_group(s):
    f = np.random.default_rng(8).normal(0, 0.01, N_DAYS)
    fr = base_frames()
    for i, t in enumerate(("D01", "D02", "D03")):                                    # raw correlation about 0.55: under 0.8, but one proxy group
        fr[t] = _factor_frame(20 + i, f, 0.75, 100 + 10 * i, volume=9_000_000)
    d = make_data(s, fr)
    book = d.scorebook(END)
    g = {book.proxy.groups[t] for t in ("D01", "D02", "D03")}
    assert len(g) == 1, "fixture: the three must share a proxy group"
    p = build_starter(req(risk_level="aggressive"), d, variants=False)
    picked = [x.ticker for x in p.picks if x.ticker in ("D01", "D02", "D03")]
    assert len(picked) == 2
    skip = next(k for k in p.skips if k.ticker in ("D01", "D02", "D03"))
    assert skip.rule == "R2_GROUP_CAP" and "proxy" in skip.reason and "limit is 2" in skip.reason
    one = build_starter(req(risk_level="aggressive"), make_data(Settings(_env_file=None, advisor_starter_max_per_group=1), fr), variants=False)
    assert len([x for x in one.picks if x.ticker in ("D01", "D02", "D03")]) == 1


# --- rule 3: number of stocks --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("amount, level, want", [(30_000, "moderate", 1), (60_000, "moderate", 2), (80_000, "aggressive", 3),
                                                 (1_000_000, "moderate", 8), (1_000_000, "conservative", 8),
                                                 (150_000, "conservative", 4)])   # conservative: 8 for the starter since D48 (risk.py: 5)
def test_number_of_stocks_scales_with_the_amount(data, amount, level, want):
    p = build_starter(req(amount_pkr=amount, risk_level=level), data, variants=False)
    assert p.n_positions_target == want and len(p.picks) == want
    if want <= 2:
        assert any("small amount" in n for n in p.notes)


def test_a_tiny_amount_still_gives_one_stock_and_says_why(data):
    p = build_starter(req(amount_pkr=10_000), data, variants=False)
    assert p.n_positions_target == 1 and len(p.picks) <= 1
    assert any("small amount" in n for n in p.notes) and any("weight cap" in n for n in p.notes)


# --- rule 4: cash, caps, lots, fees ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("amount, level", [(1_000_000, "moderate"), (60_000, "conservative"), (7_654_321.37, "aggressive"), (123_456.78, "moderate")])
def test_lots_fees_and_cash_add_up_exactly_to_the_amount(data, s, amount, level):
    p = build_starter(req(amount_pkr=amount, risk_level=level), data, variants=False)
    risk = LEVELS[level]
    assert sum(paisa(x.cost_pkr) for x in p.picks) + paisa(p.cash_left_pkr) == paisa(amount)
    assert paisa(p.invested_pkr) + paisa(p.total_fees_pkr) + paisa(p.cash_left_pkr) == paisa(amount)
    c = p.cash
    assert paisa(c.reserve_pkr) + paisa(c.unallocated_by_caps_pkr) + paisa(c.lot_rounding_pkr) == paisa(c.total_pkr) == paisa(p.cash_left_pkr)
    assert c.reserve_pkr == pytest.approx(risk.cash_reserve * amount, abs=0.01) and c.lot_rounding_pkr >= 0 and c.unallocated_by_caps_pkr >= 0
    assert p.cash_left_pkr >= risk.cash_reserve * amount - 0.01
    for x in p.picks:
        f = fees("buy", x.shares, x.price_pkr, s)
        assert x.fees == f and paisa(x.cost_pkr) == paisa(x.value_pkr) + paisa(f.total_pkr) and f.total_pkr > 0
        assert x.shares == x.lots * x.lot_size and x.value_pkr <= risk.max_weight * amount + 0.01
        assert x.cost_pkr <= x.target_weight * amount + 0.01
    assert paisa(p.total_fees_pkr) == sum(paisa(x.fees.total_pkr) for x in p.picks)


MV_ONLY = {"advisor_starter_weights": {"conservative": "min_variance", "moderate": "min_variance", "aggressive": "min_variance"}}


def test_weights_are_minimum_variance_with_inverse_volatility_fallback():
    # D49: minimum variance is the default at moderate again; this checks the method itself, its fallback, and that the blend option keeps it
    p = build_starter(req(), make_data(Settings(_env_file=None, **MV_ONLY)), variants=False)
    assert p.weights_method.startswith("minimum variance")
    s2 = Settings(_env_file=None, advisor_starter_max_cov_condition=1.0001, **MV_ONLY)
    q = build_starter(req(), make_data(s2), variants=False)
    assert q.weights_method.startswith("inverse volatility (fallback: the covariance is unstable")
    blend = {"advisor_starter_weights": {"conservative": "blend", "moderate": "blend", "aggressive": "blend"}}
    b = build_starter(req(), make_data(Settings(_env_file=None, advisor_starter_max_cov_condition=1.0001, **blend)), variants=False)
    assert "50% inverse volatility (fallback: the covariance is unstable" in b.weights_method      # the blend keeps the fallback
    assert sum(x.target_weight for x in q.picks) == pytest.approx(1 - LEVELS["moderate"].cash_reserve, abs=1e-5)


def test_too_few_stocks_for_the_cap_put_every_pick_at_the_cap(data):
    p = build_starter(req(amount_pkr=120_000, risk_level="conservative"), data, variants=False)     # 3 stocks (amount) x 10 % < 80 %
    assert len(p.picks) == 3 and all(x.target_weight == pytest.approx(0.10) for x in p.picks)
    assert p.cash.unallocated_by_caps_pkr == pytest.approx(60_000, abs=0.05)
    full = build_starter(req(amount_pkr=1_000_000, risk_level="conservative"), data, variants=False)  # D48: 8 x 10 % = the 80 % investable
    assert len(full.picks) == 8 and full.cash.unallocated_by_caps_pkr == 0 and full.cash.unallocated_note is None


def test_lot_size_rounds_positions_and_an_unaffordable_lot_is_skipped(s):
    s100 = Settings(_env_file=None, lot_size_psx=100)
    fr = _with(base_frames(), "D01", frame(209, n=N_DAYS, end=END, start=5_000, vol=0.006, volume=200_000))   # one lot: PKR 500,000
    p = build_starter(req(amount_pkr=1_000_000), make_data(s100, fr), variants=False)
    assert all(x.shares % 100 == 0 and x.lot_size == 100 for x in p.picks)
    assert "D01" not in {x.ticker for x in p.picks}
    sk = [k for k in p.skips if k.ticker == "D01"]
    assert not sk or sk[0].rule == "R4_LOTS"


# --- rule 5: beginners ---------------------------------------------------------------------------------------------------------------------
def test_beginner_gets_tranches_that_add_up_to_the_picks(data, s):
    p = build_starter(req(experience="beginner"), data, variants=False)
    init = [t for t in p.tranches if t.kind == "initial"]
    assert len(init) == s.advisor_starter_tranches == 3 and [t.week for t in init] == [0, 2, 4]
    for x in p.picks:
        assert sum(i.shares for t in init for i in t.items if i.ticker == x.ticker) == x.shares
    assert all("suggestion, not an order" in t.note for t in init)
    assert not [t for t in build_starter(req(experience="expert"), data, variants=False).tranches if t.kind == "initial"]


def test_monthly_topup_is_shown_as_extra_tranches(data):
    p = build_starter(req(experience="expert", monthly_topup=50_000), data, variants=False)
    tops = [t for t in p.tranches if t.kind == "topup"]
    assert [t.month for t in tops] == [1, 2, 3]
    for t in tops:
        assert t.cost_pkr <= 50_000 * (1 - LEVELS["moderate"].cash_reserve) + 0.01 and t.items
        assert {i.ticker for i in t.items} <= {x.ticker for x in p.picks} and "indicative" in t.note


def test_beginner_tiebreak_prefers_lower_volatility_then_liquidity(data, s):
    pl = _Planner(req(experience="beginner"), "moderate", data, {}, s, data.scorebook(END), data.market.as_of(END))
    cands = [_Cand("AAA", 0, 70.04, 30.0, 1e8, 100, None), _Cand("BBB", 0, 69.96, 20.0, 1e8, 100, None),
             _Cand("CCC", 0, 70.0, 20.0, 5e8, 100, None), _Cand("DDD", 0, 75.0, 50.0, 1e7, 100, None)]
    assert [c.ticker for c in pl.order(list(cands))] == ["DDD", "CCC", "BBB", "AAA"]
    pl2 = _Planner(req(experience="expert"), "moderate", data, {}, s, data.scorebook(END), data.market.as_of(END))
    assert [c.ticker for c in pl2.order(list(cands))] == ["AAA", "BBB", "CCC", "DDD"]       # non-beginners: the ranking as given


# --- rule 6: debate views ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("view, words", [(DebateView(direction="down", confidence=0.8, composite=0.9), "down"),
                                         (DebateView(direction="up", confidence=0.8, composite=0.9, contested=True), "contested"),
                                         (DebateView(direction="flat", confidence=0.0, composite=0.9, abstained=True), "abstained"),
                                         (DebateView(direction="up", confidence=0.8, composite=0.3), "below 0.4"),
                                         (DebateView(direction="up", confidence=0.8, composite=None), "no faithfulness composite")])
def test_a_pick_with_a_bad_debate_is_swapped_for_the_next_candidate(data, view, words):
    before = build_starter(req(), data, variants=False)
    first = before.picks[0].ticker
    after = build_starter(req(), data, {first: view.model_copy(update={"run_id": "run-x"})}, variants=False)
    assert first not in {x.ticker for x in after.picks}
    sw = next(w for w in after.swaps if w.ticker == first)
    assert words in sw.reason and sw.run_id == "run-x"
    assert sw.replaced_by in {x.ticker for x in after.picks} and sw.replaced_by not in {x.ticker for x in before.picks}
    assert len(after.picks) == len(before.picks)
    assert any(e.rule == "R6_DEBATE_SWAP" and first in e.tickers and "in its place" in e.text for e in after.trace)
    assert set(x.ticker for x in after.picks) == set(x.ticker for x in before.picks) - {first} | {sw.replaced_by}


def test_callable_before_and_after_debates(data):
    pre = build_starter(req(), data)
    assert pre.status == "preliminary" and pre.to_debate == [x.ticker for x in pre.picks]
    views = {t: good(f"run-{t}") for t in pre.to_debate}
    post = build_starter(req(), data, views)
    assert post.status == "final" and post.final and not post.to_debate
    assert [x.ticker for x in post.picks] == [x.ticker for x in pre.picks]
    assert all(x.status == "debated" and x.debate.run_id == f"run-{x.ticker}" for x in post.picks)
    part = build_starter(req(), data, {pre.to_debate[0]: good()})
    assert part.status == "preliminary" and part.to_debate == pre.to_debate[1:]


def test_hold_direction_passes_and_debate_problem_text():
    assert debate_problem(DebateView(direction="hold", composite=0.5), 0.4) is None
    assert debate_problem(DebateView(direction="up", composite=0.4), 0.4) is None                 # at the threshold passes
    assert "below 0.4" in debate_problem(DebateView(direction="up", composite=0.39), 0.4)


def test_a_debate_view_dated_after_as_of_is_refused(data):
    with pytest.raises(StarterInputError, match="look-ahead"):
        build_starter(req(), data, {"D01": DebateView(direction="up", composite=0.9, as_of=date(2026, 12, 9))})


# --- rule 7: risk, outcomes, variants ------------------------------------------------------------------------------------------------------
def test_risk_band_label_and_outcome_range(data, s):
    p = build_starter(req(), data, variants=False)
    lab = band_label(p.risk.volatility_pct, p.risk.worst_drawdown_1y_pct, "moderate", "balanced", s)
    assert p.risk.band["label"] == lab.label and p.risk.band["band"]["risk_level"] == "moderate"
    o = p.outcomes
    assert o.p10_pct <= o.median_pct <= o.p90_pct and 0 <= o.share_loss <= 1
    assert o.days_requested == 250 and o.days_simulated == 250 and o.draws == s.advisor_starter_sim_draws
    assert "only 250 trading days" in o.note and "fees" in o.note
    short = build_starter(req(horizon="under_1y"), data, variants=False).outcomes
    assert short.days_simulated == 125 and "only" not in short.note


def test_fees_lower_the_outcomes(s):
    cheap = Settings(_env_file=None, fee_broker_pct=0.0, fee_broker_min_per_share_pkr=0.0, fee_exchange_clearing_pct=0.0, fee_cvt_pct=0.0)
    a = build_starter(req(), make_data(s), variants=False)
    b = build_starter(req(), make_data(cheap), variants=False)
    assert [x.ticker for x in a.picks] == [x.ticker for x in b.picks]
    assert b.total_fees_pkr == 0 and a.total_fees_pkr > 0 and a.outcomes.mean_pct < b.outcomes.mean_pct


def test_variants_are_one_level_safer_and_riskier_and_differ_in_band(data):
    p = build_starter(req(risk_level="moderate"), data)
    assert set(p.variants) == {"safer", "riskier"}
    assert p.variants["safer"].risk_level == "conservative" and p.variants["riskier"].risk_level == "aggressive"
    bands = {k: v.risk.band["band"] for k, v in p.variants.items()}
    assert bands["safer"] != p.risk.band["band"] != bands["riskier"]
    assert bands["safer"]["vol_high"] <= p.risk.band["band"]["vol_low"] <= p.risk.band["band"]["vol_high"] <= bands["riskier"]["vol_low"]
    assert not p.variants["safer"].variants and not p.variants["riskier"].variants
    cons = build_starter(req(risk_level="Conservative"), data)
    assert set(cons.variants) == {"riskier"} and any("No safer variant" in n for n in cons.variant_notes)
    aggr = build_starter(req(risk_level="Growth"), data)
    assert aggr.risk_level == "aggressive" and set(aggr.variants) == {"safer"} and any("No riskier variant" in n for n in aggr.variant_notes)


# --- no look-ahead and no recomputation ----------------------------------------------------------------------------------------------------
def test_data_after_as_of_does_not_change_the_plan(s):
    early = date(2026, 10, 30)
    fr = base_frames()
    a = build_starter(req(as_of=early, experience="beginner"), make_data(s, fr))
    changed = {}
    rng = np.random.default_rng(5)
    for t, f in fr.items():
        g = f.copy()
        later = g["date"] > early
        for c in ("open", "high", "low", "close"):
            g.loc[later, c] = (g.loc[later, c] * rng.uniform(0.5, 1.5, later.sum())).round(2)
        g.loc[later, "volume"] = 1.0
        changed[t] = g
    b = build_starter(req(as_of=early, experience="beginner"), make_data(s, changed))
    assert a.model_dump(mode="json") == b.model_dump(mode="json")
    assert all(x.price_date == early for x in a.picks) and a.risk.last_date <= early and a.outcomes.last_date <= early


def test_changing_risk_level_or_goal_does_not_recompute_the_scorebook(data, monkeypatch):
    calls = {"book": 0}
    real = scorecard_mod.build_scorebook

    def counting(*a, **k):
        calls["book"] += 1
        return real(*a, **k)

    monkeypatch.setattr(scorecard_mod, "build_scorebook", counting)
    build_starter(req(), data)
    assert calls["book"] == 1

    def boom(*a, **k):
        raise AssertionError("percentiles recomputed")

    monkeypatch.setattr(scorecard_mod, "percentile_ranks", boom)
    monkeypatch.setattr(scorecard_mod, "compute_metrics", boom)
    for level in ("Conservative", "Balanced", "Growth"):
        for goal in ("preserve", "growth", "stability"):
            build_starter(req(risk_level=level, goal=goal, experience="beginner"), data)
    assert calls["book"] == 1


# --- inputs -----------------------------------------------------------------------------------------------------------------------------------
def test_request_validation():
    r = req(risk_level="Balanced", goal="Growth", avoid=[" ogdc ", "OGDC", ""])
    assert r.risk_level == "moderate" and r.goal == "growth" and r.avoid == ["OGDC"]
    for bad in (dict(amount_pkr=0), dict(risk_level="wild"), dict(goal="moon"), dict(horizon="10y"), dict(experience="guru"), dict(monthly_topup=-1)):
        with pytest.raises(ValidationError):
            req(**bad)


def test_as_of_must_be_a_trading_day_with_data(data):
    with pytest.raises(StarterInputError, match="not a trading day"):
        build_starter(req(as_of=date(2026, 12, 6)), data)                                    # a Sunday
    with pytest.raises(StarterInputError, match="after the newest price"):
        build_starter(req(as_of=date(2026, 12, 9)), data)


def test_horizon_days_setting_is_validated():
    assert validate_horizon_days({"under_1y": 60, "1_3y": 250, "3y_plus": 250})["under_1y"] == 60
    for bad in ({"under_1y": 60}, {"under_1y": 0, "1_3y": 250, "3y_plus": 250}, {"under_1y": 60, "1_3y": 2.5, "3y_plus": 250}):
        with pytest.raises(ValueError):
            validate_horizon_days(bad)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, advisor_starter_horizon_days={"under_1y": 60})


def test_no_stock_passing_gives_an_empty_plan_with_all_cash(s):
    fr = {t: frame(400 + i, n=N_DAYS, end=END, start=100, volume=10_000) for i, t in enumerate(DEBATABLE + FILLER)}   # all illiquid
    p = build_starter(req(), make_data(s, fr), variants=False)
    assert p.status == "empty" and not p.picks and p.cash_left_pkr == 1_000_000 and p.risk is None and p.outcomes is None
    assert any("whole amount stays in cash" in n for n in p.notes)


def test_starter_reuses_the_shared_weight_code():
    import app.advisor.weights as w
    import scripts.advisor_calibration as cal

    assert cal.min_variance is w.min_variance and cal.inverse_vol is w.inverse_vol and cal.project_capped_simplex is w.project_capped_simplex


def test_starter_imports_no_debate_model_or_faithfulness_code():
    from pathlib import Path

    for name in ("starter.py", "starter_schemas.py", "weights.py"):
        src = (Path(__file__).resolve().parents[1] / "app" / "advisor" / name).read_text(encoding="utf-8")
        for bad in ("app.agents", "app.llm", "app.faithfulness", "app.portfolio.debates", "app.evidence"):
            assert bad not in src, (name, bad)
