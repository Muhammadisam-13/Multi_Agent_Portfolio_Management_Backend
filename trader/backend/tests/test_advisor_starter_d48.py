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
