"""Decisions D48 and D49 (Shahzeb, 2026-12-09) on the starter portfolio, after the real-price checks (docs/advisor/advisor-starter-real.md).
Synthetic prices only; no network, no model, no database."""

from datetime import date

import numpy as np
import pytest

import app.portfolio.market as market_mod
from app.advisor.data import AdvisorData
from app.advisor.starter import build_starter
from app.advisor.starter_schemas import StarterRequest
from app.core.config import Settings
from app.portfolio.market import MarketData
from app.portfolio.risk import LEVELS
from app.portfolio.wording import banned_hits
from tests.advisor_fixtures import END, realistic_frames, realistic_universe


def rdata(s: Settings | None = None, n: int = 40, days: int = 600, seed: int = 7) -> AdvisorData:
    s = s or Settings(_env_file=None)
    fr = realistic_frames(n, days, seed=seed)
    return AdvisorData(MarketData(fr, "synthetic (realistic)", s), [], s, "synthetic", realistic_universe(fr), sorted(fr))


def rreq(**kw) -> StarterRequest:
    base = dict(amount_pkr=1_000_000, risk_level="moderate", goal="balanced", horizon="1_3y", experience="beginner", as_of=END)
    base.update(kw)
    return StarterRequest(**base)


@pytest.fixture(scope="module")
def data():
    return rdata()


# --- P5: one AsOfView per as_of -----------------------------------------------------------------------------------------------------------
def test_one_view_per_as_of_is_kept_and_indicators_are_computed_once(monkeypatch):
    d = rdata()
    calls = {"n": 0}
    real = market_mod.compute_indicators

    def counting(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(market_mod, "compute_indicators", counting)
    build_starter(rreq(), d)
    first = calls["n"]
    assert 0 < first <= len(d.market.frames)                         # at most once per ticker, for three levels
    assert d.as_of_view(END) is d.as_of_view(END)
    for level in LEVELS:
        for goal in ("balanced", "stability", "preserve"):
            build_starter(rreq(risk_level=level, goal=goal, amount_pkr=500_000), d)
    assert calls["n"] == first                                       # nothing recomputed across plans, levels and goals
    other = date(2026, 11, 30)
    assert d.as_of_view(other) is not d.as_of_view(END) and d.as_of_view(other).as_of == other


# --- P1: a pick the weights starve is dropped, named, and replaced ---------------------------------------------------------------------------
def _floor(p, s: Settings) -> float:
    return min(s.advisor_starter_min_position_pkr, LEVELS[p.risk_level].max_weight * p.amount_pkr)


MV_ONLY = Settings(_env_file=None, advisor_starter_weights={"conservative": "min_variance", "moderate": "min_variance",
                                                           "aggressive": "min_variance"})


@pytest.fixture(scope="module")
def mvdata():
    """Minimum variance alone at every level: the case P1 was decided for (the default blend's tilted half rarely starves a pick)."""
    return rdata(MV_ONLY)


@pytest.mark.parametrize("amount", [300_000, 1_000_000, 5_000_000])
def test_no_pick_is_left_under_the_minimum_position_and_the_cause_is_named(mvdata, amount):
    s = mvdata.settings
    p = build_starter(rreq(amount_pkr=amount), mvdata, variants=False)
    floor = _floor(p, s)
    assert p.picks and all(x.target_weight * amount >= floor - 0.01 for x in p.picks)
    dropped = [k for k in p.skips if k.rule == "R4_MIN_POSITION"]
    assert dropped, "fixture: minimum variance should starve at least one moderate pick"
    assert all(k.ticker not in {x.ticker for x in p.picks} for k in dropped)
    assert all(k.reason.startswith("minimum variance gave it ") and f"under the minimum position of PKR {floor:,.0f}" in k.reason for k in dropped)
    assert any("gave it no weight" in k.reason for k in dropped)
    tr = next(t for t in p.trace if t.rule == "R4_MIN_POSITION")
    assert set(tr.tickers) == {k.ticker for k in dropped} and "replaced by the next candidates" in tr.text
    assert not next(t for t in p.trace if t.rule == "R4_LOTS").tickers          # no pick is lost at the lots step for want of weight
    if amount >= 1_000_000:
        assert len(p.picks) == p.n_positions_target                              # the next candidates filled the places
    elif len(p.picks) < p.n_positions_target:                                    # 300k: the candidates ran out, and the plan says so
        assert any(n.startswith(f"Only {len(p.picks)} of the {p.n_positions_target} stocks") for n in p.notes)
    assert all("R4_MIN_POSITION" in x.why.rules for x in p.picks)


def test_picks_at_the_weight_cap_are_never_dropped_for_being_small(data):
    p = build_starter(rreq(amount_pkr=100_000, risk_level="conservative"), data, variants=False)   # cap 10 % = PKR 10,000 < 25,000
    assert len(p.picks) == p.n_positions_target == 3
    assert not [k for k in p.skips if k.rule == "R4_MIN_POSITION"]
    assert all(x.target_weight == pytest.approx(0.10) for x in p.picks)
    assert "every pick's budget reaches PKR 10,000" in next(t for t in p.trace if t.rule == "R4_MIN_POSITION").text


def test_too_small_names_the_weighting_method_and_the_amount(data):
    from app.advisor.starter import _Cand, _Planner

    r = rreq(amount_pkr=1_000_000)
    pl = _Planner(r, "moderate", data, {}, data.settings, data.scorebook(END), data.as_of_view(END))
    a, b, c = (_Cand(t, i, 50.0, 0.3, 1e8, 100.0, None) for i, t in enumerate(("A", "B", "C"), start=1))
    out = pl.too_small([a, b, c], {"A": 0.0, "B": 0.012, "C": 0.10}, "minimum variance")
    assert [k.ticker for k in out] == ["A", "B"]
    assert out[0].reason.startswith("minimum variance gave it no weight (0 % of the amount)")
    assert out[1].reason.startswith("minimum variance gave it 1.20% of the amount (PKR 12,000)") and "PKR 25,000" in out[1].reason


# --- P2: weighting per level; planned volatility is ordered by level -----------------------------------------------------------------------
# P2 as first decided (minimum variance, minimum variance, inverse volatility) ordered the levels on this fixture until P3 gave conservative 8
# stocks, all at the 10 % cap; then conservative came out riskier than moderate (e.g. seed 99: 15.12 / 14.94 / 17.61). D48 made a blend the
# default for that reason. D49 (Shahzeb, 2026-12-09) made P2 the default again, because on REAL prices (2026-12-08) P2 kept the levels ordered and
# all three plans in their bands, while the blend put moderate 0.52 points above its band. The blend stays an option and is tested below too.
BLEND = {"conservative": "blend", "moderate": "blend", "aggressive": "blend"}
BLEND_S = Settings(_env_file=None, advisor_starter_weights=BLEND)


def test_weighting_method_per_level(data):
    m = {lv: build_starter(rreq(risk_level=lv), data, variants=False).weights_method for lv in LEVELS}
    assert m["conservative"].startswith("every pick at the 10% weight cap")          # 8 x 10 % = the 80 % investable: the cap decides
    assert m["moderate"].startswith("minimum variance on ")
    assert m["aggressive"].startswith("inverse volatility (the aggressive level's method, D48)")
    wide = rdata(Settings(_env_file=None, advisor_starter_max_stocks={"conservative": 12}))
    mod = build_starter(rreq(risk_level="conservative", amount_pkr=1_000_000), wide, variants=False)
    assert mod.weights_method.startswith("minimum variance on ")                      # with room to choose, conservative is minimum variance


def test_the_blend_is_still_an_option(data):
    d = rdata(BLEND_S)
    m = {lv: build_starter(rreq(risk_level=lv), d, variants=False).weights_method for lv in ("moderate", "aggressive")}
    assert m["moderate"].startswith("blend (D48): 50% minimum variance on ") and "50% fit-score-tilted near-equal weights" in m["moderate"]
    assert m["aggressive"].startswith("fit-score-tilted near-equal weights") and "0 % minimum variance, D48" in m["aggressive"]


def _ordered_case(method, seed, amount, xfail=None):
    marks = [pytest.mark.xfail(strict=True, reason=xfail)] if xfail else []
    return pytest.param(method, seed, amount, marks=marks, id=f"{method}-seed{seed}-{amount}")


# The grid was fixed before either method was chosen; its known failures stay visible as strict xfails rather than dropped.
P2_KNOWN = "known failure of P2 on this fixture (D48, kept by D49): conservative's 8 picks at the 10 % cap are riskier than moderate's minimum variance"
KNOWN = {("p2", 99, 500_000): P2_KNOWN, ("p2", 99, 1_000_000): P2_KNOWN, ("p2", 99, 5_000_000): P2_KNOWN,
         ("blend", 23, 5_000_000): "near tie under the blend: moderate 15.10 % vs aggressive 15.08 % (D48)"}


@pytest.mark.parametrize("method, seed, amount", [_ordered_case(m, sd, a, KNOWN.get((m, sd, a)))
                                                  for m in ("p2", "blend") for sd in (7, 23, 99) for a in (100_000, 500_000, 1_000_000, 5_000_000)])
def test_planned_volatility_is_ordered_conservative_moderate_aggressive(method, seed, amount):
    key = (method, seed)
    d = _DATA.get(key) or _DATA.setdefault(key, rdata(BLEND_S if method == "blend" else None, seed=seed))
    vols = [raw_plan(rreq(amount_pkr=amount, risk_level=lv), d).risk.volatility_pct for lv in ("conservative", "moderate", "aggressive")]
    assert vols[0] <= vols[1] <= vols[2], vols


def raw_plan(r: StarterRequest, d: AdvisorData):
    """Each level's plan as the weighting makes it, before D49's volatility retry and band swap (which test the band, not the method)."""
    from app.advisor.starter import _Planner

    return _Planner(r, r.risk_level, d, {}, d.settings, d.scorebook(r.as_of), d.as_of_view(r.as_of)).build()


_DATA: dict[tuple, AdvisorData] = {}


def test_weight_settings_are_validated_and_the_blend_can_be_restored():
    from pydantic import ValidationError

    s = Settings(_env_file=None)
    assert s.advisor_starter_weights == {"conservative": "min_variance", "moderate": "min_variance", "aggressive": "inverse_vol"}   # D49
    assert s.advisor_starter_mv_share == {"conservative": 1.0, "moderate": 0.5, "aggressive": 0.0}
    for bad in ({"conservative": "blend", "moderate": "blend"}, {"conservative": "blend", "moderate": "equal", "aggressive": "blend"}):
        with pytest.raises(ValidationError, match="ADVISOR_STARTER_WEIGHTS"):
            Settings(_env_file=None, advisor_starter_weights=bad)
    for bad in ({"conservative": 1.0, "moderate": 0.5}, {"conservative": 1.2, "moderate": 0.5, "aggressive": 0.0}):
        with pytest.raises(ValidationError, match="ADVISOR_STARTER_MV_SHARE"):
            Settings(_env_file=None, advisor_starter_mv_share=bad)
    d = rdata(BLEND_S)
    assert build_starter(rreq(risk_level="moderate"), d, variants=False).weights_method.startswith("blend (D48)")


def test_blend_is_the_mix_of_its_two_parts_and_respects_the_cap(data):
    from app.advisor.starter import _Planner

    r = rreq(risk_level="moderate")
    pl = _Planner(r, "moderate", data, {}, BLEND_S, data.scorebook(END), data.as_of_view(END))
    taken = [f"R{i:02d}" for i in range(8)]
    scores = {t: 40.0 + 3 * i for i, t in enumerate(taken)}
    ret = data.as_of_view(END).daily_returns(taken, 250)
    cap = 0.15 / 0.90
    mv, _, _ = pl._min_variance(ret, taken, cap)
    tilt = pl._tilted(taken, cap, scores)
    w, text, kind = pl._blend(ret, taken, cap, scores)
    assert w == pytest.approx(0.5 * mv + 0.5 * tilt) and w.sum() == pytest.approx(1) and w.max() <= cap + 1e-9
    assert tilt == pytest.approx([x / sum(scores.values()) for x in scores.values()])   # under the cap: proportional to the fit score
    assert kind.startswith("the 50% / 50% blend of minimum variance")


# --- P3: conservative holds up to 8 stocks in the starter; uninvested cash is shown first, with the reason -------------------------------------
def test_conservative_starter_holds_eight_stocks_and_fills_the_investable_part(data):
    p = raw_plan(rreq(risk_level="conservative"), data)              # before D49's retry: on this fixture the plan is above its band (drawdown)
    assert p.n_positions_target == 8 and len(p.picks) == 8
    assert all(x.target_weight == pytest.approx(0.10) for x in p.picks)                       # the 10 % cap is unchanged
    assert p.cash.unallocated_by_caps_pkr == 0 and p.cash.unallocated_pct == 0 and p.cash.unallocated_note is None
    tr = next(t for t in p.trace if t.rule == "R3_POSITIONS").text
    assert "allows 8 (ADVISOR_STARTER_MAX_STOCKS; app/portfolio/risk.py has 5)" in tr
    assert LEVELS["conservative"].max_stocks == 5                                             # risk.py itself is not changed


@pytest.mark.parametrize("amount, level, k", [(100_000, "conservative", 3), (100_000, "moderate", 3), (60_000, "aggressive", 2)])
def test_small_amounts_show_the_uninvested_cash_first_with_the_reason(data, amount, level, k):
    p = build_starter(rreq(amount_pkr=amount, risk_level=level), data, variants=False)
    risk = LEVELS[level]
    c = p.cash
    assert len(p.picks) == k and c.unallocated_by_caps_pkr > 0
    want = (1 - risk.cash_reserve - k * risk.max_weight) * amount
    assert c.unallocated_by_caps_pkr == pytest.approx(want, abs=0.05) and c.unallocated_pct == pytest.approx(want / amount, abs=1e-6)
    note = c.unallocated_note
    assert note and p.notes[0] == note and note.startswith(f"Cash not invested: PKR {want:,.2f}")
    assert f"capped at {risk.max_weight:.0%}" in note and "minimum sensible position" in note and "not raised" in note


def test_the_note_names_too_few_candidates_when_the_rules_leave_fewer_stocks():
    s = Settings(_env_file=None)
    fr = realistic_frames(40, 600, seed=7)
    d = AdvisorData(MarketData(fr, "synthetic (realistic)", s), [], s, "synthetic", realistic_universe(fr, n_debatable=4), sorted(fr))
    p = build_starter(rreq(risk_level="conservative"), d, variants=False)                     # only 4 debatable stocks, 8 places
    k = len(p.picks)
    assert 0 < k < p.n_positions_target == 8
    assert p.notes[0].startswith("Cash not invested") and f"only {k} of the 8 stocks" in p.notes[0]


def test_max_stocks_setting_is_validated():
    from pydantic import ValidationError

    assert Settings(_env_file=None).advisor_starter_max_stocks == {"conservative": 8}
    for bad in ({"careful": 8}, {"moderate": 0}, {"aggressive": 31}):
        with pytest.raises(ValidationError, match="ADVISOR_STARTER_MAX_STOCKS"):
            Settings(_env_file=None, advisor_starter_max_stocks=bad)
    five = Settings(_env_file=None, advisor_starter_max_stocks={})
    assert build_starter(rreq(risk_level="conservative"), rdata(five), variants=False).n_positions_target == 5


# --- D49 (extends D48 P6): a plan above its band, at any level and for any goal, is retried once with a tighter target; still above, it is not
# recommended, and the plan one level safer is shown when it fits the requested band ------------------------------------------------------------
# On this fixture (seed 7, PKR 1m, P2 weights) the 1-year drawdowns are high: with the default bands the conservative and moderate plans are above
# their bands (by drawdown) and the aggressive one fits. Values printed by a probe on 2026-12-09.
GOALS5 = ("balanced", "preserve", "growth", "income", "stability")


@pytest.mark.parametrize("goal", GOALS5)
def test_a_plan_above_its_band_is_retried_once_and_the_retried_plan_is_shown(data, goal):
    raw = raw_plan(rreq(goal=goal), data)
    assert raw.risk.band["label"] == "above"
    p = build_starter(rreq(goal=goal), data)
    vr, s = p.vol_retry, data.settings
    assert vr is not None and vr.used and vr.after_label == "fits" and 0 < vr.scale < 1
    assert p.recommended and p.not_recommended_reason is None and p.risk_level == "moderate" and p.band_swap is None
    assert (vr.before_volatility_pct, vr.before_drawdown_pct) == (raw.risk.volatility_pct, raw.risk.worst_drawdown_1y_pct)
    band = p.risk.band["band"]
    assert vr.target_drawdown_pct == pytest.approx(s.advisor_starter_vol_retry_share * band["drawdown_high"], abs=0.01)
    assert p.risk.worst_drawdown_1y_pct <= band["drawdown_high"] and p.risk.volatility_pct <= band["vol_high"]
    assert [x.ticker for x in p.picks] == [x.ticker for x in raw.picks]                       # the same picks, smaller weights
    assert all(x.target_weight == pytest.approx(y.target_weight * vr.scale, rel=1e-4) for x, y in zip(p.picks, raw.picks))
    c = p.cash
    assert c.held_for_volatility_pkr > 0 and p.notes[0].startswith("Kept in cash to stay inside the risk band: PKR")
    assert paisa(c.total_pkr) == paisa(c.reserve_pkr) + paisa(c.unallocated_by_caps_pkr) + paisa(c.lot_rounding_pkr) + paisa(c.held_for_volatility_pkr)
    assert paisa(p.amount_pkr) == paisa(p.invested_pkr) + paisa(p.total_fees_pkr) + paisa(c.total_pkr)
    assert next(t for t in p.trace if t.rule == "R7_VOL_RETRY").text == vr.reason and p.plan_id != raw.plan_id
    assert p.variants["safer"].vol_retry is not None and p.variants["safer"].vol_retry.used        # every level, the variants too
    assert p.variants["riskier"].vol_retry is None and p.variants["riskier"].risk.band["label"] == "fits"
    assert not banned_hits(" ".join(p.notes))


def test_the_retry_aims_at_the_drawdown_on_the_plans_own_path_not_a_straight_line(data):
    """Worst drawdown does not scale in proportion to the weights (compounding): a straight-line scale lands above the target on this fixture."""
    from app.advisor.starter import retry_scale
    from app.advisor.weights import max_drawdown

    raw = raw_plan(rreq(goal="preserve"), data)
    view, L = data.as_of_view(END), data.settings.history_lookback_days
    target = 26.0
    k = retry_scale(raw, view, L, 1e9, target)
    t = [x.ticker for x in raw.picks]
    pr = view.daily_returns(t, L)[t].to_numpy(dtype=float) @ np.array([x.value_pkr / raw.amount_pkr for x in raw.picks])
    assert max_drawdown(k * pr) == pytest.approx(target, abs=1e-6)
    assert max_drawdown(target / raw.risk.worst_drawdown_1y_pct * pr) > target + 0.5          # the straight line would miss the band
    assert retry_scale(raw, view, L, raw.risk.volatility_pct / 2, 1e9) == pytest.approx(0.5, abs=1e-3)   # volatility is exact


def test_a_retry_that_would_put_a_pick_under_the_minimum_position_is_not_used():
    d = rdata(Settings(_env_file=None, advisor_starter_min_position_pkr=100_000))
    p = build_starter(rreq(goal="balanced"), d)
    assert not p.recommended and p.vol_retry is not None and not p.vol_retry.used
    assert "not usable" in p.vol_retry.reason and "the volatility target gave it" in p.vol_retry.reason and "PKR 100,000" in p.vol_retry.reason
    assert p.notes[0] == p.not_recommended_reason and p.not_recommended_reason.startswith("Not recommended: this moderate plan for balanced")
    assert p.cash.held_for_volatility_pkr == 0 and p.risk.band["label"] == "above"
    assert [t.rule for t in p.trace].count("R7_NOT_RECOMMENDED") == 1


# bands set so that, with the retry OFF, the moderate plan of every goal (about 14.7 to 15.0 % / 35 to 36 %) is above the moderate band, and the
# conservative plan (about 13.2 to 14.0 % / 29.6 to 31.6 %) fits its own band and the moderate band; ADVISOR_STABILITY_BAND_POINT 1.0 keeps the
# stability band as wide as the others
SWAP_BANDS = {"conservative": {"vol_low": 5.0, "vol_high": 14.5, "drawdown_low": 3.0, "drawdown_high": 32.0},
              "moderate": {"vol_low": 10.0, "vol_high": 14.6, "drawdown_low": 20.0, "drawdown_high": 33.0},
              "aggressive": {"vol_low": 14.6, "vol_high": 20.0, "drawdown_low": 33.0, "drawdown_high": 45.0}}
NO_RETRY = dict(advisor_starter_vol_retry=False)


@pytest.fixture(scope="module")
def swapdata():
    return rdata(Settings(_env_file=None, advisor_risk_bands=SWAP_BANDS, advisor_stability_band_point=1.0, **NO_RETRY))


@pytest.mark.parametrize("goal", GOALS5)
def test_still_above_shows_the_safer_plan_that_fits_the_requested_band_for_every_goal(swapdata, goal):
    p = build_starter(rreq(goal=goal), swapdata)
    sw = p.band_swap
    assert sw is not None and p.risk_level == "conservative" and p.recommended
    assert (sw.requested_level, sw.shown_level, sw.requested_label, sw.shown_label) == ("moderate", "conservative", "above", "fits")
    assert sw.shown_volatility_pct == p.risk.volatility_pct and sw.band["vol_high"] == SWAP_BANDS["moderate"]["vol_high"]
    assert p.notes[0] == sw.reason and "shown instead" in sw.reason and "(D48, D49)" in sw.reason and "not recommended" in sw.reason
    assert next(t for t in p.trace if t.rule == "R7_BAND_SWAP").text == sw.reason
    risky = p.variants["riskier"]
    assert risky.risk_level == "moderate" and not risky.recommended and risky.notes[0] == risky.not_recommended_reason
    assert "no retry was made (ADVISOR_STARTER_VOL_RETRY is off)" in risky.not_recommended_reason
    assert "safer" not in p.variants and p.variant_notes == ["No safer variant: conservative is the safest level."]


@pytest.mark.parametrize("variants", [True, False])
def test_the_honest_above_label_stays_when_the_safer_plan_is_not_recommended_either(variants):
    d = rdata(Settings(_env_file=None, **NO_RETRY))                                  # default bands: conservative and moderate both above
    p = build_starter(rreq(goal="stability"), d, variants=variants)
    assert p.band_swap is None and p.risk_level == "moderate" and p.risk.band["label"] == "above" and not p.recommended
    assert p.notes[0] == p.not_recommended_reason and "riskier than the level you chose" in p.not_recommended_reason
    tr = next(t for t in p.trace if t.rule == "R7_BAND_SWAP").text
    assert "the conservative plan was tried" in tr and "not recommended at its own level" in tr and "keeps its honest 'above' label" in tr
    if variants:
        assert set(p.variants) == {"safer", "riskier"} and not p.variants["safer"].recommended and p.variants["riskier"].recommended


def test_conservative_above_has_no_safer_plan_to_try():
    d = rdata(Settings(_env_file=None, **NO_RETRY))
    p = build_starter(rreq(goal="preserve", risk_level="conservative"), d, variants=False)
    assert p.band_swap is None and p.risk.band["label"] == "above" and not p.recommended
    assert "no safer level than conservative exists" in next(t for t in p.trace if t.rule == "R7_BAND_SWAP").text


def test_a_plan_that_fits_is_never_retried_or_swapped(data):
    p = build_starter(rreq(risk_level="aggressive"), data, variants=False)
    assert p.risk.band["label"] == "fits" and p.recommended and p.vol_retry is None and p.band_swap is None
    assert p.cash.held_for_volatility_pkr == 0 and not [t for t in p.trace if t.rule in ("R7_VOL_RETRY", "R7_BAND_SWAP", "R7_NOT_RECOMMENDED")]


def test_retry_settings_are_validated():
    from pydantic import ValidationError

    s = Settings(_env_file=None)
    assert s.advisor_starter_vol_retry is True and s.advisor_starter_vol_retry_share == 0.95
    for bad in (0.0, 1.0, 1.2):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, advisor_starter_vol_retry_share=bad)


def paisa(x: float) -> int:
    return int(round(x * 100))
