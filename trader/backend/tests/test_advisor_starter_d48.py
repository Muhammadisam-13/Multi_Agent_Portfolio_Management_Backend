"""Decision D48 (Shahzeb, 2026-12-09) on the starter portfolio, after the real-price check (docs/advisor/advisor-starter-real.md section 5).
Synthetic prices only; no network, no model, no database."""

from datetime import date

import pytest

import app.portfolio.market as market_mod
from app.advisor.data import AdvisorData
from app.advisor.starter import build_starter
from app.advisor.starter_schemas import StarterRequest
from app.core.config import Settings
from app.portfolio.market import MarketData
from app.portfolio.risk import LEVELS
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


@pytest.mark.parametrize("amount", [300_000, 1_000_000, 5_000_000])
def test_no_pick_is_left_under_the_minimum_position_and_the_cause_is_named(data, amount):
    s = data.settings
    p = build_starter(rreq(amount_pkr=amount), data, variants=False)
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


# --- P2: aggressive uses inverse volatility; planned volatility is ordered by level -----------------------------------------------------------
def test_weighting_method_per_level(data):
    m = {lv: build_starter(rreq(risk_level=lv), data, variants=False).weights_method for lv in ("moderate", "aggressive")}
    assert m["moderate"].startswith("minimum variance")
    assert m["aggressive"].startswith("inverse volatility (the aggressive level's method, D48)")


@pytest.mark.parametrize("seed", [7, 23, 99])
@pytest.mark.parametrize("amount", [100_000, 500_000, 1_000_000, 5_000_000])
def test_planned_volatility_is_ordered_conservative_moderate_aggressive(seed, amount):
    d = _DATA.get(seed) or _DATA.setdefault(seed, rdata(seed=seed))
    vols = [build_starter(rreq(amount_pkr=amount, risk_level=lv), d, variants=False).risk.volatility_pct for lv in ("conservative", "moderate", "aggressive")]
    assert vols[0] <= vols[1] <= vols[2], vols


_DATA: dict[int, AdvisorData] = {}


def test_weight_methods_setting_is_validated():
    from pydantic import ValidationError

    s = Settings(_env_file=None)
    assert s.advisor_starter_weights == {"conservative": "min_variance", "moderate": "min_variance", "aggressive": "inverse_vol"}
    for bad in ({"conservative": "min_variance", "moderate": "min_variance"}, {"conservative": "min_variance", "moderate": "equal",
                                                                               "aggressive": "inverse_vol"}):
        with pytest.raises(ValidationError, match="ADVISOR_STARTER_WEIGHTS"):
            Settings(_env_file=None, advisor_starter_weights=bad)
    all_mv = Settings(_env_file=None, advisor_starter_weights={k: "min_variance" for k in LEVELS})
    assert build_starter(rreq(risk_level="aggressive"), rdata(all_mv), variants=False).weights_method.startswith("minimum variance")
