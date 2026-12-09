"""Advisor build plan B2 item 6: the information-coefficient script (scripts/advisor_ic.py) on a synthetic fixture only. No database, no network."""

from datetime import date

import pandas as pd
import pytest

from app.advisor.scorecard import build_scorebook, overall_score
from scripts.advisor_ic import main, month_ends, monthly_ic, period_return, spearman, synthetic_frames
from tests.portfolio_helpers import psettings


def test_month_ends_are_the_last_trading_day_of_each_month():
    f = pd.DataFrame({"date": list(pd.bdate_range("2026-01-26", "2026-03-04").date)})
    assert month_ends({"A": f}) == [date(2026, 1, 30), date(2026, 2, 27)]


def test_spearman_by_hand():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert spearman([1, 2], [1, 2]) is None


def test_monthly_ic_on_a_fixture(tmp_path):
    s = psettings(tmp_path)
    frames = synthetic_frames(12, 400)
    res = monthly_ic(frames, s, "balanced", "Balanced", "fixture")
    assert res["risk_level"] == "moderate" and res["months"] >= 5
    for r in res["rows"]:
        assert r["n"] == 12 and (r["ic"] is None or -1 <= r["ic"] <= 1) and r["score_date"] < r["return_to"]
    # the score of a month uses only prices up to its date: rebuilding on frames cut at that date gives the same scores
    d = date.fromisoformat(res["rows"][0]["score_date"])
    cut = {t: f[f["date"] <= d] for t, f in frames.items()}
    a, b = build_scorebook(frames, d, s, "x"), build_scorebook(cut, d, s, "x")
    assert [overall_score(a.families[t], "balanced", s) for t in a.universe] == [overall_score(b.families[t], "balanced", s) for t in b.universe]


def test_period_return_needs_both_dates(tmp_path):
    s = psettings(tmp_path)
    f = synthetic_frames(1, 60)["S000"]
    d0, d1 = f["date"].iloc[10], f["date"].iloc[30]
    assert period_return(f, d0, d1, s) == pytest.approx(f["close"].iloc[30] / f["close"].iloc[10] - 1)
    assert period_return(f, date(2001, 1, 1), d1, s) is None


def test_cli_runs_on_the_synthetic_fixture(tmp_path, capsys):
    out = tmp_path / "ic.json"
    assert main(["--synthetic", "8", "--days", "330", "--json", str(out)]) == 0
    assert "mean IC" in capsys.readouterr().out and out.exists()
