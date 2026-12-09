"""Goals for the advisor (advisor build plan B2; advisor-plan.md section 2, advisor-plan-v2.md section 2): family weights and goal filters.

* Goals: preserve, income, growth, stability, balanced. Their family weights are a SETTING (ADVISOR_GOAL_WEIGHTS), not code constants;
  starting values from the plans, team to confirm, never tuned on test outcomes.
* Families: risk, liquidity and trend are scored today (from prices only). beta, income, quality, value, sector and shariah have no data yet:
  they are listed in `not_scored` with the reason and the weights are renormalised over the families that are scored. A missing family is
  never filled with zero (that would punish every stock alike and hide the gap).
* Goal filters (stock level, before ranking), a PERCENTILE rule within the scoring universe at as_of (D46): stability keeps the stocks whose
  250-day volatility is among the lowest share of the scored stocks (setting ADVISOR_FILTER_KEEP_SHARE: a third / a half / two thirds at
  conservative / moderate / aggressive); preserve does the same with the worst drawdown over the last year. Until D46 they compared one stock
  with a PORTFOLIO band, which excluded 89 to 100 % of the KSE-100 (docs/advisor/advisor-calibration.md). income needs a dividend record,
  which does not exist today, so that filter is SKIPPED and said so. A filter whose metric is missing excludes the stock (it cannot be
  checked), with the reason.

Every public function takes the risk level and the goal as arguments (the scorecard's numbers do not depend on them; advisor-plan-v2 section 1).
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Mapping

import numpy as np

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


FILTER_METRIC = {"stability": "vol_250", "preserve": "max_drawdown_1y"}      # lower is better for both
FILTER_LABEL = {"stability": "250-day volatility", "preserve": "worst drawdown over 1 year"}
FILTER_UNIT = {"stability": "% a year", "preserve": "%"}
SHARE_WORDS = {1 / 3: "lowest third", 1 / 2: "lowest half", 2 / 3: "lowest two thirds"}


def validate_keep_share(v: Mapping[str, Mapping[str, float]]) -> dict[str, dict[str, float]]:
    """Exactly the filtered goals (stability, preserve) and the three levels; each share in (0, 1]; conservative <= moderate <= aggressive."""
    from app.portfolio.risk import LEVELS

    if set(v) != set(FILTER_METRIC):
        raise ValueError(f"ADVISOR_FILTER_KEEP_SHARE needs exactly the goals {', '.join(FILTER_METRIC)}; got {', '.join(sorted(v))}")
    out = {}
    for goal, shares in v.items():
        if set(shares) != set(LEVELS):
            raise ValueError(f"ADVISOR_FILTER_KEEP_SHARE {goal}: needs exactly the levels {', '.join(LEVELS)}")
        sh = {lv: float(shares[lv]) for lv in LEVELS}
        if any(not (0 < x <= 1) for x in sh.values()):
            raise ValueError(f"ADVISOR_FILTER_KEEP_SHARE {goal}: each share must be > 0 and <= 1")
        if not sh["conservative"] <= sh["moderate"] <= sh["aggressive"]:
            raise ValueError(f"ADVISOR_FILTER_KEEP_SHARE {goal}: a riskier level must keep at least as many stocks (conservative <= moderate <= aggressive)")
        out[goal] = sh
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


@dataclass(frozen=True)
class FilterUniverse:
    """The scoring universe's distribution of the filter metrics at one as_of: metric -> the sorted, non-missing values of the scored stocks.
    Built once per as_of (in the ScoreBook); the filters read it, so a goal or risk-level change recomputes nothing."""

    as_of: str
    values: dict[str, tuple[float, ...]]

    def size(self, metric: str) -> int:
        return len(self.values.get(metric, ()))


def filter_universe(metrics: Mapping[str, Mapping[str, float | None]], as_of: str) -> FilterUniverse:
    """`metrics`: ticker -> its scorecard metrics, for every scored stock at as_of."""
    vals = {}
    for m in FILTER_METRIC.values():
        xs = [x[m] for x in metrics.values() if x.get(m) is not None and np.isfinite(x[m])]
        vals[m] = tuple(sorted(float(v) for v in xs))
    return FilterUniverse(as_of, vals)


def percentile_lower_better(x: float, values: tuple[float, ...]) -> float:
    """Percentile of x among the sorted `values` (x one of them), 100 = lowest: 100 x (values above x + half of the OTHER values equal to it)
    / (n - 1); one value alone gets 50. The same formula as the scorecard's percentile_ranks (app/advisor/scorecard.py)."""
    n = len(values)
    if n <= 1:
        return 50.0
    lo, hi = bisect_left(values, x), bisect_right(values, x)
    above, equal_others = n - hi, max(hi - lo - 1, 0)
    return 100.0 * (above + 0.5 * equal_others) / (n - 1)


def keep_share(goal: str, risk_level: str, settings: Settings) -> float:
    from app.advisor.riskband import to_risk_level

    return float(settings.advisor_filter_keep_share[check_goal(goal)][to_risk_level(risk_level)])


def cutoff_value(values: tuple[float, ...], share: float) -> float | None:
    """The metric value at the share's quantile of the universe (numpy linear interpolation): with distinct values, a stock passes exactly when
    its value is at or below it. Shown in the reason; the decision itself uses the percentile."""
    return float(np.quantile(values, share)) if values else None


def _share_words(share: float) -> str:
    for k, w in SHARE_WORDS.items():
        if math.isclose(share, k, abs_tol=1e-9):
            return w
    return f"lowest {100 * share:.0f} %"


def goal_filter(metrics: Mapping[str, float | None], as_of: str, risk_level: str, goal: str, settings: Settings,
                universe: FilterUniverse | None = None) -> FilterResult:
    """Does one stock pass the goal's filter? `metrics` are its scorecard metrics (vol_250, max_drawdown_1y in %); `universe` is the scoring
    universe's distribution at the same as_of (needed by stability and preserve: the rule is a percentile WITHIN the universe, D46).

    stability / preserve: the stock passes when its percentile on the metric (100 = the lowest value of the scored stocks) is at least
    100 x (1 - keep share), keep share from ADVISOR_FILTER_KEEP_SHARE for the goal and level. Ties at the edge count half, as in the scorecard."""
    from app.advisor.riskband import to_risk_level

    g, level = check_goal(goal), to_risk_level(risk_level)
    if g in FILTER_METRIC:
        m, label, unit = FILTER_METRIC[g], FILTER_LABEL[g], FILTER_UNIT[g]
        x = metrics.get(m)
        if x is None or not np.isfinite(x):
            return FilterResult(False, f"{g} filter: the {label} to {as_of} cannot be computed (history too short), so it cannot be checked")
        if universe is None:
            raise ValueError(f"the {g} filter needs the scoring universe's distribution at {as_of} (a percentile rule within the universe, D46)")
        vals = universe.values.get(m, ())
        share = keep_share(g, level, settings)
        pct = percentile_lower_better(float(x), vals)
        need = 100.0 * (1.0 - share)
        cut = cutoff_value(vals, share)
        words = _share_words(share)
        where = (f"{label} {x:.2f} {unit} (to {as_of}) is at percentile {pct:.1f} of the {len(vals)} scored stocks (100 = lowest); "
                 f"{g} at {level} keeps the {words} (percentile >= {need:.1f}, about {cut:.2f} {unit} or less)")
        if pct + 1e-9 >= need:
            return FilterResult(True, f"{g} filter: {where}: passes")
        return FilterResult(False, f"{g} filter: {where}: excluded")
    if g == "income":
        return FilterResult(True, "no income filter applied", (INCOME_SKIPPED,))
    return FilterResult(True, f"goal {g} has no filter")
