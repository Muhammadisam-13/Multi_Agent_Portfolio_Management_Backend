"""scripts/advisor_starter_check.py (advisor build plan B3a2): the read-only check of build_starter. Synthetic fixture only; no network, no database."""

from datetime import date

import pytest

from scripts.advisor_starter_check import AMOUNTS, EXTRA_GOALS, REMOVAL_RULES, main, requests, run_all, summarize, synthetic_data
from app.advisor.starter import build_starter
from app.portfolio.risk import LEVELS


@pytest.fixture(scope="module")
def data():
    return synthetic_data(40, 400)


def test_requests_are_the_task_grid():
    rs = requests(date(2026, 12, 8))
    assert len(rs) == 13
    assert [(r.amount_pkr, r.risk_level, r.goal) for r in rs[:9]] == [(float(a), lv, "balanced") for a in AMOUNTS for lv in LEVELS]
    assert [(r.amount_pkr, r.risk_level, r.goal) for r in rs[9:]] == [(1_000_000.0, "moderate", g) for g in EXTRA_GOALS]
    assert all(r.horizon == "1_3y" and r.experience == "beginner" and r.as_of == date(2026, 12, 8) for r in rs)


def test_summary_counts_add_up(data):
    plan = build_starter(requests()[4], data)                   # PKR 1,000,000 moderate balanced
    s = summarize(plan, data.universe.tickers(), 0.0)
    removed_first = sum(v["first"] for k, v in s["removed"].items() if k != "R1_UNIVERSE")
    assert s["scoring_universe"] == len(data.scorebook(plan.as_of).universe)
    assert removed_first + s["not_debatable"] + s["candidates"] == s["scoring_universe"]
    assert set(s["removed"]) == set(REMOVAL_RULES)
    assert all(v["any"] >= v["first"] >= v["debatable_first"] for v in s["removed"].values())
    assert len(s["picks"]) == len(plan.picks) <= s["n_target"]
    assert s["cash_left_pkr"] == pytest.approx(s["amount_pkr"] - s["invested_pkr"] - s["fees_pkr"], abs=0.01)
    assert s["status"] == "preliminary" and s["risk"]["band"] in ("below", "fits", "above")
    assert set(s["excluded_debatable_reasons"]) == set(s["excluded_debatable"])


def test_run_all_and_main_print_numbers_only(data, capsys, tmp_path):
    res = run_all(data, requests()[:2])
    assert [r["amount_pkr"] for r in res] == [100_000.0, 100_000.0] and all(r["seconds"] >= 0 for r in res)
    out = tmp_path / "out.json"
    assert main(["--synthetic", "30", "--days", "300", "--json", str(out)]) == 0
    text = capsys.readouterr().out
    assert "synthetic fixture" in text and "postgres" not in text.lower() and out.exists()
