"""Advisor B6: scripts/advisor_smoke.py runs the starter, Q2 and Q3 advice end to end with FakeLLM on the synthetic snapshot, prints one line per rule
and exits 0. Synthetic data only; no network, no model."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "advisor_smoke.py"


def load():
    spec = importlib.util.spec_from_file_location("advisor_smoke", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_smoke_runs_on_the_synthetic_snapshot_and_every_rule_passes_or_is_skipped(capsys):
    smoke = load()
    code = smoke.main([])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "SUMMARY:" in out and " 0 failed" in out
    for rule in ("no look-ahead", "ticker isolation", "a stock that can't be debated is never bought", "do no harm", "the debate cap",
                 "turnover under the limit", "a plan above its band is never recommended", "the explanation check and its template fallback",
                 "risk ordering conservative <= moderate <= aggressive"):
        assert rule in out, rule
    assert "FAIL" not in out and "seconds per stage" in out


def test_a_failing_rule_gives_a_non_zero_exit(capsys, monkeypatch):
    smoke = load()
    monkeypatch.setattr(smoke, "synthetic", lambda res, tm: res.add("a rule", ["it broke"]))
    assert smoke.main([]) == 1
    assert "FAIL  a rule" in capsys.readouterr().out
