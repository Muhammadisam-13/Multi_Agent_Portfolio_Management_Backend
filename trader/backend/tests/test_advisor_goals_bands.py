"""Advisor build plan B2: risk-level names, risk bands, band labels, goal weights as settings and goal filters. No data, no model."""

import pytest
from pydantic import ValidationError

from app.advisor.goals import GOALS, NOT_SCORED_REASONS, filter_universe, goal_filter, goal_weights, validate_goal_weights
from app.advisor.riskband import band_for, band_label, limits_for_level, stability_vol_cap, to_risk_level
from app.core.config import Settings
from app.portfolio.risk import params_for


# The label and filter tests below use B2's starting bands, pinned here, so they test the logic whatever the defaults are (D45 changed the defaults).
B2_BANDS = {"conservative": {"vol_low": 8.0, "vol_high": 16.0, "drawdown_low": 8.0, "drawdown_high": 20.0},
            "moderate": {"vol_low": 12.0, "vol_high": 22.0, "drawdown_low": 15.0, "drawdown_high": 30.0},
            "aggressive": {"vol_low": 18.0, "vol_high": 32.0, "drawdown_low": 25.0, "drawdown_high": 45.0}}


@pytest.fixture
def s():
    return Settings(_env_file=None, advisor_risk_bands=B2_BANDS)


def test_default_bands_are_the_d45_calibration():
    b = Settings(_env_file=None).advisor_risk_bands
    assert b["conservative"] == {"vol_low": 12.0, "vol_high": 17.5, "drawdown_low": 8.0, "drawdown_high": 17.5}
    assert b["moderate"] == {"vol_low": 17.5, "vol_high": 23.5, "drawdown_low": 17.5, "drawdown_high": 27.5}
    assert b["aggressive"] == {"vol_low": 23.5, "vol_high": 29.0, "drawdown_low": 27.5, "drawdown_high": 37.5}
    d = Settings(_env_file=None)
    c, m, a = (band_for(x, "balanced", d) for x in ("Conservative", "Balanced", "Growth"))
    assert c.vol_high <= m.vol_high <= a.vol_high and c.drawdown_high <= m.drawdown_high <= a.drawdown_high


def test_one_function_maps_app_names_to_backend_levels():
    assert to_risk_level("Conservative") == "conservative"
    assert to_risk_level("Balanced") == "moderate" and to_risk_level(" balanced ") == "moderate"
    assert to_risk_level("Growth") == "aggressive"
    for backend in ("conservative", "moderate", "aggressive"):
        assert to_risk_level(backend) == backend
    with pytest.raises(ValueError, match="unknown risk level"):
        to_risk_level("YOLO")


def test_level_limits_come_from_portfolio_risk(s):
    assert limits_for_level("Growth", "growth") == params_for("aggressive")
    assert limits_for_level("Balanced", "preserve") == params_for("moderate")
    with pytest.raises(ValueError, match="unknown goal"):
        limits_for_level("Balanced", "lottery")


@pytest.mark.parametrize("vol, dd, label", [
    (25.0, 20.0, "above"),          # volatility above 22
    (15.0, 35.0, "above"),          # drawdown above 30
    (10.0, 10.0, "below"),          # both below the lower edges (12, 15)
    (10.0, 20.0, "fits"),           # volatility below but drawdown inside: not "below"
    (15.0, 20.0, "fits"),
    (22.0, 30.0, "fits"),           # the edges are inside the band
])
def test_band_labels_moderate(s, vol, dd, label):
    res = band_label(vol, dd, "Balanced", "balanced", s)
    assert res.label == label and res.band.risk_level == "moderate"
    assert res.text == {"fits": "Fits your risk", "below": "Below your risk", "above": "Above your risk"}[label]


def test_stability_lowers_the_volatility_edge_of_the_band(s):
    assert stability_vol_cap("moderate", s) == pytest.approx(17.0)            # 12 + 0.5 x (22 - 12)
    assert band_label(18.0, 20.0, "moderate", "balanced", s).label == "fits"
    res = band_label(18.0, 20.0, "moderate", "stability", s)
    assert res.label == "above" and "17.00" in res.reason
    assert band_for("moderate", "stability", s).vol_high == pytest.approx(17.0)


def test_bands_order_conservative_never_riskier_than_growth(s):
    c, m, a = (band_for(x, "balanced", s) for x in ("Conservative", "Balanced", "Growth"))
    assert c.vol_high <= m.vol_high <= a.vol_high and c.drawdown_high <= m.drawdown_high <= a.drawdown_high


def test_band_label_rejects_missing_or_negative(s):
    with pytest.raises(ValueError):
        band_label(float("nan"), 10.0, "moderate", "balanced", s)
    with pytest.raises(ValueError):
        band_label(-1.0, 10.0, "moderate", "balanced", s)


def test_bands_and_goal_weights_are_settings(s):
    bands = {k: dict(v) for k, v in s.advisor_risk_bands.items()}
    bands["moderate"]["vol_high"] = 30.0
    s2 = Settings(_env_file=None, advisor_risk_bands=bands)
    assert band_label(25.0, 20.0, "moderate", "balanced", s2).label == "fits"
    w = {k: dict(v) for k, v in s.advisor_goal_weights.items()}
    w["growth"] = {"trend": 1.0}
    s3 = Settings(_env_file=None, advisor_goal_weights=w)
    assert goal_weights("growth", "moderate", s3).used == {"trend": 1.0}


def test_bad_settings_are_refused(s):
    w = {k: dict(v) for k, v in s.advisor_goal_weights.items()}
    with pytest.raises(ValidationError, match="unknown families"):
        Settings(_env_file=None, advisor_goal_weights={**w, "growth": {"astrology": 1.0, "trend": 1.0}})
    with pytest.raises(ValidationError, match="exactly the goals"):
        Settings(_env_file=None, advisor_goal_weights={k: v for k, v in w.items() if k != "income"})
    with pytest.raises(ValidationError, match="scored family"):
        Settings(_env_file=None, advisor_goal_weights={**w, "income": {"income": 1.0}})
    b = {k: dict(v) for k, v in s.advisor_risk_bands.items()}
    b["moderate"]["vol_low"] = 40.0
    with pytest.raises(ValidationError, match="low <= high"):
        Settings(_env_file=None, advisor_risk_bands=b)


def test_starting_weights_are_the_plans(s):
    w = s.advisor_goal_weights
    assert w["preserve"] == {"risk": 40, "liquidity": 20, "quality": 20, "income": 20}
    assert w["income"] == {"income": 40, "quality": 25, "risk": 20, "liquidity": 15}
    assert w["growth"] == {"trend": 30, "quality": 30, "value": 15, "risk": 15, "liquidity": 10}
    assert w["stability"] == {"risk": 50, "liquidity": 25, "trend": 25}
    assert set(w) == set(GOALS) and validate_goal_weights(w) == w


def test_goal_weights_renormalise_and_list_what_is_missing(s):
    gw = goal_weights("preserve", "Conservative", s)
    assert gw.used == pytest.approx({"risk": 40 / 60, "liquidity": 20 / 60}) and gw.risk_level == "conservative"
    missing = {d["family"]: d for d in gw.not_scored}
    assert set(missing) == set(NOT_SCORED_REASONS) and missing["quality"]["goal_weight"] == 20
    bal = goal_weights("balanced", "moderate", s)
    assert bal.used == pytest.approx({"risk": 1 / 3, "liquidity": 1 / 3, "trend": 1 / 3})


def test_goal_filters(s):
    """D46: stability / preserve are a percentile rule within the scoring universe (details in tests/test_advisor_filters.py)."""
    uni = filter_universe({f"T{i}": {"vol_250": 10.0 + i, "max_drawdown_1y": 5.0 + i} for i in range(10)}, "2026-12-08")
    calm = {"vol_250": 11.0, "max_drawdown_1y": 6.0}                                 # second lowest of 10: percentile 88.9
    wild = {"vol_250": 19.0, "max_drawdown_1y": 14.0}                                # highest: percentile 0
    st = goal_filter(calm, "2026-12-08", "Conservative", "stability", s, uni)
    assert st.passed and "percentile 88.9 of the 10 scored stocks" in st.reason and "2026-12-08" in st.reason
    assert not goal_filter(wild, "2026-12-08", "Growth", "stability", s, uni).passed
    pr = goal_filter(wild, "2026-12-08", "Growth", "preserve", s, uni)
    assert not pr.passed and "14.00" in pr.reason and "lowest two thirds" in pr.reason
    assert goal_filter(calm, "2026-12-08", "Conservative", "preserve", s, uni).passed
    inc = goal_filter(wild, "2026-12-08", "moderate", "income", s)
    assert inc.passed and "dividend record" in inc.skipped[0]
    assert goal_filter(wild, "2026-12-08", "moderate", "growth", s).passed
    nodata = goal_filter({"vol_250": None, "max_drawdown_1y": None}, "2026-12-08", "moderate", "preserve", s, uni)
    assert not nodata.passed and "cannot be checked" in nodata.reason
    with pytest.raises(ValueError, match="scoring universe"):
        goal_filter(calm, "2026-12-08", "moderate", "stability", s)
