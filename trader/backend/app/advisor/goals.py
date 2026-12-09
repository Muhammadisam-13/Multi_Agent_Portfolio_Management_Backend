"""Goals for the advisor (advisor build plan B2; advisor-plan.md section 2, advisor-plan-v2.md section 2): family weights and goal filters.

* Goals: preserve, income, growth, stability, balanced. Their family weights are a SETTING (ADVISOR_GOAL_WEIGHTS), not code constants;
  starting values from the plans, team to confirm, never tuned on test outcomes.
* Families: risk, liquidity and trend are scored today (from prices only). beta, income, quality, value, sector and shariah have no data yet:
  they are listed in `not_scored` with the reason and the weights are renormalised over the families that are scored. A missing family is
  never filled with zero (that would punish every stock alike and hide the gap).
* Goal filters (stock level, before ranking): stability excludes stocks whose 250-day volatility is above the stability cap of the band;
  preserve excludes stocks whose worst drawdown over the last year is above the band; income needs a dividend record, which does not exist
  today, so that filter is SKIPPED and said so. A filter whose metric is missing excludes the stock (it cannot be checked), with the reason.

Every public function takes the risk level and the goal as arguments (the scorecard's numbers do not depend on them; advisor-plan-v2 section 1).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from app.core.config import Settings

GOALS = ("preserve", "income", "growth", "stability", "balanced")
SCORED_FAMILIES = ("risk", "liquidity", "trend")
NOT_SCORED_REASONS: dict[str, str] = {
    "beta": "the KSE-100 index series is not in the central database, so beta to the market cannot be computed",
    "income": "no dividend record: dividends are not parsed into amounts per share (many notices are image-only)",
    "quality": "no earnings history: the results table covers about 6 months, too short for growth or stability of earnings",
    "value": "no book value or shares outstanding (fundamentals loader not built), so no P/E, P/B or market cap",
    "sector": "no sector tags in the data; a correlation group (a proxy, not a sector) is shown instead",
    "shariah": "no KMI All-Share constituent list is loaded",
}
FAMILIES = SCORED_FAMILIES + tuple(NOT_SCORED_REASONS)


def validate_goal_weights(v: Mapping[str, Mapping[str, float]]) -> dict[str, dict[str, float]]:
    """Exactly the five goals; only known families; weights >= 0; each goal has at least one positive weight on a scored family."""
    if set(v) != set(GOALS):
        raise ValueError(f"ADVISOR_GOAL_WEIGHTS needs exactly the goals {', '.join(GOALS)}; got {', '.join(sorted(v))}")
    out = {}
    for goal, w in v.items():
        unknown = sorted(set(w) - set(FAMILIES))
        if unknown:
            raise ValueError(f"goal {goal}: unknown families {', '.join(unknown)}; use {', '.join(FAMILIES)}")
        ww = {f: float(x) for f, x in w.items()}
        if any(x < 0 for x in ww.values()):
            raise ValueError(f"goal {goal}: weights must be >= 0")
        if not any(ww.get(f, 0) > 0 for f in SCORED_FAMILIES):
            raise ValueError(f"goal {goal}: needs a positive weight on at least one scored family ({', '.join(SCORED_FAMILIES)})")
        out[goal] = ww
    return out


def check_goal(goal: str, settings: Settings | None = None) -> str:
    g = (goal or "").strip().lower()
    if g not in GOALS:
        raise ValueError(f"unknown goal {goal!r}; use one of {', '.join(GOALS)}")
    return g


@dataclass(frozen=True)
class GoalWeights:
    goal: str
    risk_level: str
    configured: dict[str, float]        # the goal's weights as set (ADVISOR_GOAL_WEIGHTS)
    used: dict[str, float]              # renormalised over the available families, summing to 1
    not_scored: tuple[dict, ...]        # {"family", "reason"} for every family left out


def goal_weights(goal: str, risk_level: str, settings: Settings, available: tuple[str, ...] | None = None,
                 missing_reasons: Mapping[str, str] | None = None) -> GoalWeights:
    """The goal's weights renormalised over `available` families (default: every scored family). `missing_reasons` gives the reason for a scored
    family that is missing for one stock (for example "no metric computable"). Every family of FAMILIES that is not used is listed in not_scored,
    including those the goal gives no weight to (they are still missing data)."""
    from app.advisor.riskband import to_risk_level

    g, level = check_goal(goal), to_risk_level(risk_level)
    avail = tuple(SCORED_FAMILIES if available is None else available)
    configured = dict(settings.advisor_goal_weights[g])
    raw = {f: w for f, w in configured.items() if w > 0 and f in avail}
    total = sum(raw.values())
    used = {f: raw[f] / total for f in sorted(raw)} if total > 0 else {}
    reasons = dict(NOT_SCORED_REASONS)
    reasons.update(missing_reasons or {})
    not_scored = tuple({"family": f, "reason": reasons.get(f, "not available for this stock"), "goal_weight": configured.get(f, 0.0)}
                       for f in FAMILIES if f not in avail)
    return GoalWeights(g, level, configured, used, not_scored)


@dataclass(frozen=True)
class FilterResult:
    passed: bool
    reason: str                         # why it passed or was excluded, with the numbers and the as_of date
    skipped: tuple[str, ...] = ()       # filters of the goal that could not run (no data), said so


INCOME_SKIPPED = ("income filter skipped: it needs a dividend record, which does not exist today (income is listed in not_scored)")


def goal_filter(metrics: Mapping[str, float | None], as_of: str, risk_level: str, goal: str, settings: Settings) -> FilterResult:
    """Does one stock pass the goal's filter? `metrics` are its scorecard metrics (vol_250, max_drawdown_1y in %)."""
    from app.advisor.riskband import band_for, stability_vol_cap, to_risk_level

    g, level = check_goal(goal), to_risk_level(risk_level)
    if g == "stability":
        cap = stability_vol_cap(level, settings)
        vol = metrics.get("vol_250")
        if vol is None:
            return FilterResult(False, f"stability filter: the 250-day volatility to {as_of} cannot be computed (history too short), so it cannot be checked")
        if vol > cap:
            return FilterResult(False, f"stability filter: 250-day volatility {vol:.2f} % a year (to {as_of}) is above the cap {cap:.2f} % "
                                       f"for {level} (low part of the band)")
        return FilterResult(True, f"stability filter: 250-day volatility {vol:.2f} % a year (to {as_of}) is within the cap {cap:.2f} %")
    if g == "preserve":
        band = band_for(level, g, settings)
        dd = metrics.get("max_drawdown_1y")
        if dd is None:
            return FilterResult(False, f"preserve filter: the 1-year drawdown to {as_of} cannot be computed (history too short), so it cannot be checked")
        if dd > band.drawdown_high:
            return FilterResult(False, f"preserve filter: worst drawdown over the year to {as_of} was {dd:.2f} %, above the band's "
                                       f"{band.drawdown_high:.2f} % for {level}")
        return FilterResult(True, f"preserve filter: worst drawdown over the year to {as_of} was {dd:.2f} %, within the band's {band.drawdown_high:.2f} %")
    if g == "income":
        return FilterResult(True, "no income filter applied", (INCOME_SKIPPED,))
    return FilterResult(True, f"goal {g} has no filter")
