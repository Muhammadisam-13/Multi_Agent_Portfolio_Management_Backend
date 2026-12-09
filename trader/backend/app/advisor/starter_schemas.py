"""Input and output of the starter portfolio (advisor build plan B3a, docs/advisor/advisor-starter.md, D47). Plain data, no logic.

The rule ids in RULES are the names every output trace uses; the doc lists the same ids.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.portfolio.fees import Fees
from app.portfolio.schemas import NOTICE as AI_WARNING      # the one AI warning text of the trader (CLAUDE.md rule 8)

Horizon = Literal["under_1y", "1_3y", "3y_plus"]
Experience = Literal["beginner", "intermediate", "expert"]
HORIZONS: tuple[str, ...] = ("under_1y", "1_3y", "3y_plus")
HORIZON_TEXT = {"under_1y": "under 1 year", "1_3y": "1 to 3 years", "3y_plus": "3 years or more"}

SOME_PICKS_WILL_LOSE = ("Some picks will lose money, and the portfolio as a whole can lose too. Returns are historical averages with ranges, "
                        "fees included; they are not forecasts.")

RULES: dict[str, str] = {
    "R1_UNIVERSE": "only stocks in the scoring universe (at least SCORING_MIN_DAYS trading days of prices up to as_of) are considered",
    "R1_AVOID": "stocks on the user's avoid list are removed",
    "R1_STALE": "a stock with no price on the as_of date is removed (stale price)",
    "R1_LIMIT": "a stock that closed at or near its daily price limit on as_of is removed",
    "R1_BREAK": "a stock with a suspected bonus / split break in the last HISTORY_LOOKBACK_DAYS trading days is removed",
    "R1_LIQUIDITY": "a stock whose 20-day median traded value is below the risk level's minimum (app/portfolio/risk.py) is removed",
    "R1_ORDER_SIZE": "a stock for which the largest order (weight cap x amount) is more than LIQUIDITY_MAX_SHARE of its 20-day median traded value is removed",
    "R1_FEES": "a stock whose round-trip fees exceed ADVISOR_STARTER_MAX_FEE_SHARE_PCT of the position's value is removed",
    "R1_GOAL_FILTER": "the goal's stock filter (percentile within the scoring universe, D46) must pass",
    "R1_DEBATABLE": "only debatable stocks (app/data/universe.json) can be picks; the others are listed as scored by code, not debated",
    "R2_RANK": "candidates are taken in order of the goal-weighted fit score (a fit score, not a return forecast)",
    "R2_CORRELATION": "a candidate is skipped if its daily-return correlation with a pick already taken is above the level's max_correlation, or unknown",
    "R2_GROUP_CAP": "at most ADVISOR_STARTER_MAX_PER_GROUP picks per sector-proxy group (a correlation group, not a sector)",
    "R3_POSITIONS": "number of stocks = min(level's max_stocks, floor(investable amount / minimum sensible position)), at least 1",
    "R3_SMALL_AMOUNT": "a small amount gives few stocks, said plainly",
    "R4_CASH_RESERVE": "the level's cash reserve stays in cash",
    "R4_WEIGHTS": ("weights by the level's method (ADVISOR_STARTER_WEIGHTS, D48: minimum variance at conservative and moderate, inverse volatility "
                   "at aggressive) on up to HISTORY_LOOKBACK_DAYS of joint returns; minimum variance falls back to inverse volatility when the "
                   "covariance is unstable"),
    "R4_WEIGHT_CAP": "no stock above the level's max_weight of the amount; what the caps cannot place stays in cash",
    "R4_MIN_POSITION": ("after weighting, a pick whose budget is under the minimum position (ADVISOR_STARTER_MIN_POSITION_PKR, or the weight cap "
                        "of the amount if smaller) is dropped with the cause named (for example 'minimum variance gave it no weight'), the next "
                        "candidate is taken and the weights are recomputed (D48)"),
    "R4_LOTS": "positions are rounded DOWN to whole lots, fees included; a pick that cannot buy one lot is dropped",
    "R5_BEGINNER_TIEBREAK": "beginners: equal fit scores (at 0.1) are ordered by lower volatility, then higher liquidity",
    "R5_TRANCHES": "beginners: a suggestion to buy in tranches a few weeks apart (not executed)",
    "R5_TOPUP": "a monthly top-up is shown as extra monthly tranches in the picks' proportions (indicative)",
    "R6_DEBATE_SWAP": "a pick whose debate is down, contested, abstained or below ADVISOR_STARTER_COMPOSITE_MIN is swapped for the next candidate",
    "R6_NOT_DEBATED": "a pick with no debate view is marked not yet debated; the plan is not final",
    "R6_DEBATED": "a pick whose debate passed the rule 6 checks",
    "R7_RISK_BAND": "portfolio volatility and worst 1-year drawdown from history, labelled against the level's risk band",
    "R7_OUTCOMES": "80 % bootstrap range of outcomes over the horizon, fees included, and the share of draws with a loss (app/portfolio/simulate.py)",
    "R7_VARIANTS": "the same rules at one risk level safer and one riskier",
    "R7_VOL_RETRY": ("every level and goal (D49): a plan above its risk band is built once more with the same picks, their weights scaled down so "
                     "the plan aims at ADVISOR_STARTER_VOL_RETRY_SHARE of the band's upper edges (volatility and worst drawdown); the money "
                     "scaled away stays in cash, shown apart; used only if the retried plan is no longer above its band"),
    "R7_NOT_RECOMMENDED": ("every level and goal (D49): a plan still above its band after the retry is marked not recommended, with a plain "
                           "warning first"),
    "R7_BAND_SWAP": ("every goal (D48, extended by D49): when the plan at the requested level is not recommended, the plan one level safer is "
                     "built; if it fits the requested level's band it is shown instead, with the swap named, otherwise the plan keeps its "
                     "honest 'above' label and stays not recommended"),
}


class StarterInputError(ValueError):
    """The request cannot be answered from the data (as_of not a trading day, a debate view dated after as_of ...)."""


class StarterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount_pkr: float = Field(gt=0, description="cash to invest, PKR")
    risk_level: str = Field(description="conservative / moderate / aggressive (app names Conservative / Balanced / Growth are mapped)")
    goal: str = Field(description="preserve / income / growth / stability / balanced")
    horizon: Horizon
    experience: Experience
    monthly_topup: float | None = Field(None, ge=0, description="PKR added every month, optional")
    avoid: list[str] = Field(default_factory=list, description="tickers the user does not want")
    as_of: date

    @field_validator("risk_level")
    @classmethod
    def _level(cls, v: str) -> str:
        from app.advisor.riskband import to_risk_level

        return to_risk_level(v)

    @field_validator("goal")
    @classmethod
    def _goal(cls, v: str) -> str:
        from app.advisor.goals import check_goal

        return check_goal(v)

    @field_validator("avoid")
    @classmethod
    def _avoid(cls, v: list[str]) -> list[str]:
        return sorted({t.strip().upper() for t in v if t and t.strip()})


class DebateView(BaseModel):
    """What the caller knows about one stock's debate (B3b runs or reuses debates; this module never does)."""

    model_config = ConfigDict(extra="forbid")

    direction: Literal["up", "down", "flat", "hold"]
    confidence: float | None = Field(None, ge=0, le=1)
    contested: bool = False
    abstained: bool = False
    composite: float | None = Field(None, ge=0, le=1, description="faithfulness composite; None counts as below the threshold")
    run_id: str | None = None
    as_of: date | None = Field(None, description="the debate's as_of; must not be after the request's")


class TraceEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule: str
    text: str
    tickers: list[str] = Field(default_factory=list)


class Exclusion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    rule: str                     # the first rule that removed it
    rules: list[str]              # every rule that would remove it
    reason: str


class Skip(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    rank: int
    rule: str
    reason: str


class Swap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    rank: int
    reason: str
    run_id: str | None
    replaced_by: str | None       # the next pick taken after it in the ranking; None: no candidate was left


class NotDebated(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    rank: int
    overall_score: float
    scorecard_id: str
    label: str = "scored by code, not debated: never a pick"


class Why(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scorecard_id: str
    rules: list[str]
    text: str


class Pick(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    name: str
    rank: int                     # position among the candidates after rule 1 (1 = best fit score)
    overall_score: float
    sector_proxy: str
    lots: int
    lot_size: int
    lot_size_status: str          # "assumed" until a per-ticker lot size is confirmed
    shares: int
    price_pkr: float
    price_date: date
    price_source: str
    value_pkr: float
    fees: Fees
    cost_pkr: float               # value + buy fees
    target_weight: float          # share of the amount before lot rounding
    weight: float                 # value / amount after lot rounding
    max_corr_with_picks: float | None
    why: Why
    evidence_depth: str
    debate: DebateView | None
    status: Literal["debated", "not_yet_debated"]


class TrancheItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    lots: int
    shares: int
    value_pkr: float
    fees_pkr: float
    cost_pkr: float


class Tranche(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    kind: Literal["initial", "topup"]
    week: int | None = None       # weeks after as_of (initial tranches)
    month: int | None = None      # months after as_of (top-ups)
    items: list[TrancheItem]
    cost_pkr: float
    fees_pkr: float
    note: str


class CashBreakdown(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_pkr: float
    reserve_pkr: float            # the level's cash reserve
    unallocated_by_caps_pkr: float    # what the weight caps could not place
    unallocated_pct: float = 0.0      # the same as a share of the amount (D48 P3)
    unallocated_note: str | None = None   # why, in words; also the plan's first note (shown prominently, D48 P3)
    lot_rounding_pkr: float       # left by rounding down to lots and by dropped picks
    held_for_volatility_pkr: float = 0.0   # kept in cash by the volatility retry (D49), apart from the reserve and the caps


class PortfolioRisk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    volatility_pct: float
    worst_drawdown_1y_pct: float
    days: int
    first_date: date
    last_date: date
    source: str
    method: str
    band: dict


class Outcomes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    horizon: str
    days_requested: int
    days_simulated: int
    draws: int
    block_days: int
    seed: int
    history_rows: int
    first_date: date | None
    last_date: date | None
    mean_pct: float
    median_pct: float
    p10_pct: float
    p90_pct: float
    share_loss: float
    source: str
    note: str


class BandSwap(BaseModel):
    """D48 P6: the plan shown was built one level safer than requested, because the requested level's plan was above its band."""
    model_config = ConfigDict(extra="forbid")

    requested_level: str
    shown_level: str
    requested_volatility_pct: float
    requested_drawdown_pct: float
    requested_label: str          # the requested plan against its own band: "above"
    shown_volatility_pct: float
    shown_drawdown_pct: float
    shown_label: str              # the plan shown, against the REQUESTED level's band: "fits"
    band: dict                    # the requested level's band
    reason: str


class VolRetry(BaseModel):
    """D49: what the one retry of a plan above its band did (same picks, weights scaled down to aim inside the band)."""
    model_config = ConfigDict(extra="forbid")

    used: bool                    # True: the retried plan is the one shown
    scale: float                  # share of each pick's weight kept (below 1)
    target_volatility_pct: float
    target_drawdown_pct: float
    before_volatility_pct: float
    before_drawdown_pct: float
    after_volatility_pct: float | None
    after_drawdown_pct: float | None
    after_label: str | None       # the retried plan against the same band
    reason: str


class StarterPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str                  # sha256 of the inputs (request, level, debate views, price source): same inputs, same id
    as_of: date
    risk_level: str
    goal: str
    horizon: str
    experience: str
    amount_pkr: float
    price_source: str
    status: Literal["preliminary", "final", "empty"]
    final: bool                   # every pick has a debate view that passed rule 6
    to_debate: list[str]          # picks not yet debated (B3b debates these, then calls again)
    picks: list[Pick]
    n_positions_target: int
    min_position_pkr: float
    invested_pkr: float
    total_fees_pkr: float
    cash_left_pkr: float
    cash: CashBreakdown
    weights_method: str
    risk: PortfolioRisk | None
    outcomes: Outcomes | None
    tranches: list[Tranche]
    swaps: list[Swap]
    skips: list[Skip]
    exclusions: list[Exclusion]
    scored_not_debated: list[NotDebated]
    scored_not_debated_total: int
    not_scored: list[dict]        # families with no data: {"family", "reason", "goal_weight"}
    assumptions: list[str]
    notes: list[str]
    some_picks_will_lose: str = SOME_PICKS_WILL_LOSE
    ai_warning: str = AI_WARNING
    trace: list[TraceEntry]
    rules: dict[str, str] = Field(default_factory=lambda: dict(RULES))
    variants: dict[str, "StarterPlan"] = Field(default_factory=dict)
    variant_notes: list[str] = Field(default_factory=list)
    band_swap: BandSwap | None = None   # D48 P6, D49: set when the plan shown is the safer plan (any goal since D49)
    recommended: bool = True            # D49: False when the plan is still above its band after the retry
    not_recommended_reason: str | None = None   # the plain warning (also the plan's first note)
    vol_retry: VolRetry | None = None   # D49: the retry of a plan above its band, if one was made


StarterPlan.model_rebuild()
