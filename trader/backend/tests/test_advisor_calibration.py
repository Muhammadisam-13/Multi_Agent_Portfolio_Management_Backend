"""Task B2b: the calibration script (scripts/advisor_calibration.py) on synthetic fixtures only. No database, no network."""

import json
from datetime import date

import numpy as np
import pytest

from app.advisor.goals import goal_filter
from app.advisor.scorecard import build_scorebook
from scripts.advisor_calibration import (MINVAR_CAP, adjusted_rand, database_frames, dist, filter_counts, inverse_vol, main, max_drawdown,
                                         min_variance, pair_overlap, project_capped_simplex, propose_bands, run)
from scripts.advisor_ic import synthetic_frames
from tests.portfolio_helpers import psettings

AS_OF = date(2026, 12, 8)


def test_dist_by_hand():
    d = dist([1, 2, 3, 4, 5, None, float("nan")])
    assert d == {"n": 5, "min": 1.0, "p10": pytest.approx(1.4), "p50": 3.0, "p90": pytest.approx(4.6), "max": 5.0}
    assert dist([]) == {"n": 0}


def test_max_drawdown_by_hand():
    assert max_drawdown(np.array([0.1, -0.5, 0.2])) == pytest.approx(50.0)
    assert max_drawdown(np.array([0.01, 0.02])) == 0.0


def test_adjusted_rand_and_pair_overlap():
    a = {"A": "P1", "B": "P1", "C": "P2", "D": "P2"}
    assert adjusted_rand(a, {"A": "X", "B": "X", "C": "Y", "D": "Y"}) == pytest.approx(1.0)       # labels do not matter
    assert adjusted_rand(a, {"A": "X", "B": "Y", "C": "X", "D": "Y"}) < 0.0
    assert adjusted_rand({"A": "P1"}, {"A": "P1"}) is None
    po = pair_overlap(a, {"A": "X", "B": "X", "C": "Y", "D": "Z", "E": "Y"})
    assert po == {"common_stocks": 4, "pairs_a": 2, "pairs_b": 1, "pairs_both": 1, "jaccard": 0.5}


def test_projection_onto_the_capped_simplex():
    rng = np.random.default_rng(1)
    for _ in range(50):
        v = rng.normal(0, 1, 12)
        w = project_capped_simplex(v, 0.15)
        assert w.sum() == pytest.approx(1.0) and w.min() >= 0 and w.max() <= 0.15 + 1e-12
    feasible = np.full(10, 0.1)
    assert project_capped_simplex(feasible, 0.15) == pytest.approx(feasible)
    with pytest.raises(ValueError):
        project_capped_simplex(np.ones(5), 0.15)


def test_min_variance_meets_the_optimality_conditions():
    rng = np.random.default_rng(7)
    x = rng.normal(0, 0.01, (250, 25)) * np.linspace(0.5, 3, 25) + rng.normal(0, 0.006, (250, 1))
    cov = np.cov(x, rowvar=False)
    w = min_variance(cov, MINVAR_CAP)
    assert w.sum() == pytest.approx(1.0) and w.min() >= -1e-12 and w.max() <= MINVAR_CAP + 1e-9
    g = 2 * cov @ w
    free = (w > 1e-6) & (w < MINVAR_CAP - 1e-6)
    lam = g[free].mean()
    assert np.allclose(g[free], lam, rtol=1e-3, atol=1e-8)                       # equal marginal variance on free weights
    assert np.all(g[w <= 1e-6] >= lam - 1e-7) and np.all(g[w >= MINVAR_CAP - 1e-6] <= lam + 1e-7)
    assert w @ cov @ w <= np.full(25, 1 / 25) @ cov @ np.full(25, 1 / 25)     # no worse than equal weight


def test_min_variance_with_a_diagonal_covariance_is_inverse_variance_when_no_cap_binds():
    var = np.array([1.0, 2.0, 4.0, 4.0, 8.0, 8.0, 8.0, 8.0]) * 1e-4
    w = min_variance(np.diag(var), 1.0)
    assert w == pytest.approx((1 / var) / (1 / var).sum(), rel=1e-5)


def test_inverse_vol_weights():
    r = np.column_stack([np.tile([0.01, -0.01], 50), np.tile([0.02, -0.02], 50)])
    assert inverse_vol(r) == pytest.approx([2 / 3, 1 / 3])


def test_propose_bands_is_thirds_of_the_pooled_range():
    rep = {"x": {"_vols": list(np.linspace(10, 40, 101)), "_dds": list(np.linspace(5, 50, 101))}}
    p = propose_bands(rep)
    b = p["bands"]
    assert p["vol_range"]["p5"] == pytest.approx(11.5) and p["vol_range"]["p95"] == pytest.approx(38.5)
    assert (b["conservative"]["vol_low"], b["conservative"]["vol_high"], b["moderate"]["vol_high"], b["aggressive"]["vol_high"]) == (11.5, 20.5, 29.5, 38.5)
    assert b["conservative"]["vol_high"] == b["moderate"]["vol_low"] and b["moderate"]["drawdown_high"] == b["aggressive"]["drawdown_low"]


def test_filter_counts_match_goal_filter(tmp_path):
    s = psettings(tmp_path)
    frames = synthetic_frames(20, 400)
    book = build_scorebook(frames, AS_OF, s, "fixture")
    c = filter_counts(book, s)
    for g in ("stability", "preserve"):
        for lv in ("conservative", "moderate", "aggressive"):
            want = sum(goal_filter(book.metrics[t].values, AS_OF.isoformat(), lv, g, s, book.filter_universe).passed for t in book.universe)
            assert c[g][lv]["passed"] == want and c[g][lv]["of"] == 20
    assert (c["stability"]["conservative"]["passed"], c["stability"]["moderate"]["passed"], c["stability"]["aggressive"]["passed"]) == (7, 10, 13)
    assert c["growth"]["moderate"]["passed"] == 20
    sub = filter_counts(book, s, ["S000", "S001", "NOPE"])
    assert sub["balanced"]["moderate"]["of"] == 2


def test_run_report_and_no_look_ahead(tmp_path):
    s = psettings(tmp_path)
    frames = synthetic_frames(30, 700)
    tickers = sorted(frames)
    debate = tickers[:25]
    early = date(2026, 6, 30)
    res = run(frames, [AS_OF, early], tickers, debate, s, "fixture", {}, with_ic=False)
    first = res["per_as_of"][0]
    assert first["stocks"]["scored"] == 30 and set(first["portfolios"]) == {"a_equal_all", "b_equal_liquid10", "c_minvar_debate25", "d_invvol_debate25"}
    for p in first["portfolios"].values():
        assert p["last_250"]["vol"] > 0 and p["windows"] >= 1 and "_vols" not in p
    assert first["portfolios"]["c_minvar_debate25"]["last_250"]["max_weight"] <= MINVAR_CAP + 1e-9
    assert len(first["liquid10"]) == 10 and set(res["top10"]) == {"preserve", "income", "growth", "stability", "balanced"}
    assert res["proxy_stability"][0]["a"] == AS_OF.isoformat() and "ic" not in res
    # every price after the early as_of changed: the early report is identical
    changed = {t: f.assign(close=np.where(f["date"] > early, f["close"] * 3, f["close"]), volume=np.where(f["date"] > early, 1, f["volume"]))
               for t, f in frames.items()}
    res2 = run(changed, [early], tickers, debate, s, "fixture", {}, with_ic=False)
    a, b = res["per_as_of"][1], res2["per_as_of"][0]
    for k in ("stocks", "filters", "portfolios", "proxy", "percentile_thresholds"):
        if k == "stocks":
            a[k].pop("scorebook_seconds"), b[k].pop("scorebook_seconds")
        assert a[k] == b[k]


def test_database_mode_refuses_without_the_settings(tmp_path):
    with pytest.raises(SystemExit):
        database_frames(psettings(tmp_path), ["OGDC"])


def test_cli_on_a_fixture(tmp_path, capsys):
    out = tmp_path / "cal.json"
    assert main(["--synthetic", "26", "--days", "600", "--as-of", "2026-12-08", "--json", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "scored 26 of 26" in printed and "proposal" in printed and "IC" in printed
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["ic"]["by_goal"]["balanced"]["months"] >= 10
