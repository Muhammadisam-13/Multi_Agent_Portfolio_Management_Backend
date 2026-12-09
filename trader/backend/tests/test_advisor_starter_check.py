"""scripts/advisor_starter_check.py (advisor build plan B3a2): the read-only check of build_starter. Synthetic fixture only; no network, no database."""

from datetime import date

import pytest

from scripts.advisor_starter_check import (AMOUNTS, EXTRA_AMOUNTS, EXTRA_GOALS, REMOVAL_RULES, break_report, compare_p2_first, main, requests,
                                           run_all, summarize, synthetic_data)
from app.advisor.starter import build_starter
from app.portfolio.risk import LEVELS


@pytest.fixture(scope="module")
def data():
    return synthetic_data(40, 400)


def test_requests_are_the_task_grid():
    rs = requests(date(2026, 12, 8))
    assert len(rs) == 15                                        # the 13 of B3a2, then D48's two amounts
    assert [(r.amount_pkr, r.risk_level, r.goal) for r in rs[:9]] == [(float(a), lv, "balanced") for a in AMOUNTS for lv in LEVELS]
    assert [(r.amount_pkr, r.risk_level, r.goal) for r in rs[9:13]] == [(1_000_000.0, "moderate", g) for g in EXTRA_GOALS]
    assert [(r.amount_pkr, r.risk_level, r.goal) for r in rs[13:]] == [(float(a), "moderate", "balanced") for a in EXTRA_AMOUNTS]
    assert EXTRA_AMOUNTS == (500_000, 10_000_000)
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
    shares = s["invested_pct"] + s["fees_pct"] + s["reserve_pct"] + s["unallocated_pct"] + s["rounding_pct"] + s["held_vol_pct"]
    assert isinstance(s["recommended"], bool) and ("vol_retry" in s)
    assert shares == pytest.approx(100, abs=0.05) and s["requested_level"] == "moderate"


def test_p2_comparison_and_break_report(data):
    cmp_ = compare_p2_first(data, date(2026, 12, 8))                              # D49: P2 is the default, so the blend is the comparison
    assert [r["risk_level"] for r in cmp_] == list(LEVELS) and not any(r["variants"] for r in cmp_)
    assert "0 % minimum variance, D48" in cmp_[2]["weights_method"]
    p2 = compare_p2_first(data, date(2026, 12, 8), {"conservative": "min_variance", "moderate": "min_variance", "aggressive": "inverse_vol"})
    assert p2[2]["weights_method"].startswith("inverse volatility (the aggressive level's method")
    assert data.settings.advisor_starter_weights["aggressive"] == "inverse_vol"    # the data's own settings are untouched
    t = sorted(data.universe.tickers())[0]
    rep = break_report(data, [t, "NOPE"], date(2026, 12, 8))
    assert rep["NOPE"] == {"error": "no prices"}
    assert set(rep[t]) == {"window_from", "breaks_all_history", "breaks_in_window"}
    assert all(e["date"] >= rep[t]["window_from"] for e in rep[t]["breaks_in_window"])


def test_run_all_and_main_print_numbers_only(data, capsys, tmp_path):
    res = run_all(data, requests()[:2])
    assert [r["amount_pkr"] for r in res] == [100_000.0, 100_000.0] and all(r["seconds"] >= 0 for r in res)
    out = tmp_path / "out.json"
    assert main(["--synthetic", "30", "--days", "300", "--json", str(out)]) == 0
    text = capsys.readouterr().out
    assert "synthetic fixture" in text and "postgres" not in text.lower() and out.exists()
    assert "time per plan (with variants): first" in text and "D48's blend" in text
    assert main(["--synthetic", "30", "--days", "300", "--warm"]) == 0                   # D49: the API's warm-up first, then the first plan
    text = capsys.readouterr().out
    assert "warm-up at 2026-12-08: 30 stocks" in text and "first" in text and "(after the warm-up)" in text


def test_break_report_finds_an_injected_split_and_the_item_near_it():
    from app.advisor.data import AdvisorData
    from app.portfolio.market import MarketData
    from app.schemas import EvidenceItem

    base = synthetic_data(30, 300)
    t = sorted(base.universe.tickers())[0]
    f = base.market.frames[t].copy()
    cols = [c for c in ("open", "high", "low", "close") if c in f]
    f.loc[f.index[-20:], cols] = f.loc[f.index[-20:], cols] * 0.5          # a 1:2 split 20 rows before the end
    split_day = f["date"].iloc[-20]
    item = EvidenceItem(id=f"{t}-ANN-1", ticker=t, source="test", kind="filing", date=split_day, text="Bonus issue announced " * 5)
    frames = {**base.market.frames, t: f}
    d = AdvisorData(MarketData(frames, "synthetic", base.settings), [item], base.settings, "synthetic", base.universe, sorted(frames))
    rep = break_report(d, [t], f["date"].iloc[-1])
    ev = [e for e in rep[t]["breaks_in_window"] if e["date"] == split_day.isoformat()]
    assert ev and ev[0]["raw_move_pct"] < -40
    assert ev[0]["items_near"] and ev[0]["items_near"][0]["days_from_break"] == 0
    assert ev[0]["items_near"][0]["text_start"].startswith("Bonus issue announced")


def test_run_advice_all_stubs_the_debate_stage(data):
    """B3c: the advice stage runs with no model, no stored run and no new debate; the explanation is the template and passes its check."""
    from scripts.advisor_starter_check import run_advice_all

    res = run_advice_all(data, requests(date(2026, 12, 8))[:2] if data.market.latest_date() >= date(2026, 12, 8) else requests(data.market.latest_date())[:2])
    assert len(res) == 2
    for r in res:
        a = r["advice"]
        assert a["stage"] == "final" and a["new_debates"] == 0 and a["stored_debates"] == 0
        assert a["explanation_source"] == "template" and a["explanation_check"] == "passed"
        assert isinstance(a["left_plan"], list) and a["timings_s"]["debates"] >= 0
    assert res[0]["advice"]["first_plan"] and not res[1]["advice"]["first_plan"]
