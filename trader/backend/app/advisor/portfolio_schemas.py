"""Input and output of Q3, the portfolio advisor (advisor build plan B5a, docs/advisor/advisor-portfolio.md, D52). Plain data, no logic.

The rule ids in PORTFOLIO_RULES are the names every candidate portfolio and the trace use (the candidate screens reuse the starter's R1_* ids).
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.advisor.starter_schemas import AI_WARNING, RULES, SOME_PICKS_WILL_LOSE, DebateView, Horizon, Outcomes, TraceEntry
from app.advisor.stock_schemas import STOCK_RULES, BandRetry, HoldingIn, OptionRisk, Trade

CandidateKind = Literal["minimal", "balanced", "goal_focused"]
Review = Literal["interactive", "deep"]
CheckKind = Literal["rule", "debate_view", "small_move", "needs_debate"]

CANDIDATE_TITLE = {"minimal": "Minimal change: fix the rule breaches only",
                   "balanced": "Balanced: fix the breaches, act on confident debates, invest spare cash at low risk",
                   "goal_focused": "Goal-focused: the same, pushed further towards your goal"}

PORTFOLIO_RULES: dict[str, str] = {
    **{k: v for k, v in RULES.items() if k.startswith("R1_")},
    "P3_INTAKE": "the review needs a risk level, a goal, a horizon and something to review (holdings with lots, cash or new cash); otherwise the questions are returned and nothing else runs",
    "P3_HOLDINGS": STOCK_RULES["Q2_HOLDINGS"],
    "P3_T0": ("tier T0, code only, every holding: scorecard, weight against the level's cap, share of the portfolio's risk, correlated pairs "
              "(the level's pairwise cap is the main guard), the sector proxy (a correlation group, labelled proxy), goal fit, stored debate, "
              "evidence depth; only flagged holdings need attention"),
    "P3_BAND": "the portfolio's volatility and worst 1-year drawdown on the holdings' joint daily returns, labelled against the band of the requested risk level and goal",
    "P3_BREACH_EXIT": "a holding whose 20-day median traded value is below the level's minimum breaks a rule: it is sold in full (no debate needed; a rule fix)",
    "P3_TRIM_CAP": "a holding above the level's weight cap is trimmed to the cap (whole lots; a rule fix, no debate needed)",
    "P3_PAIR_CAP": ("two holdings whose daily-return correlation is above the level's max_correlation are a correlated pair; when together they "
                    "are above the level's pair_max_weight, both are trimmed in proportion to their weights (a rule fix)"),
    "P3_BAND_SCALE": ("when the holdings are above the band after the other fixes, every stock holding is trimmed by the same share, in 5 % steps, "
                      "to aim at ADVISOR_STARTER_VOL_RETRY_SHARE of the band's upper edges (a rule fix); the money stays in cash"),
    "P3_DEBATE_SELL": ("only on a confident, faithful 'down' debate of the holding (the Q2 row down_confident): balanced sells half, goal-focused "
                       "sells all; a full sale needs this or a rule breach (do no harm)"),
    "P3_GOAL_MOVE": ("goal-focused only: a holding that fails the goal's filter, with no confident debate either way, sells ADVISOR_STOCK_MOVE_SHARE "
                     "of its lots (a small move, allowed on weak evidence as in Q2)"),
    "P3_DESTINATIONS": ("buys go to new candidates (scoring universe, the screens, the goal's filter, debatable only, not held, correlation with "
                        "every remaining holding at most the level's limit, the top ADVISOR_PORTFOLIO_CANDIDATES by fit score) while the level's "
                        "max_stocks leaves room, then to holdings that are debatable, pass the goal's filter and are under the cap; "
                        "ADVISOR_PORTFOLIO_NEW_STOCKS per candidate portfolio"),
    "P3_BUY_DEBATE": ("a stock is bought only on a passing debate at ADVISOR_PORTFOLIO_DEBATE_LEVEL (not down, not contested, not abstained, "
                      "composite >= ADVISOR_PORTFOLIO_COMPOSITE_MIN); a stock that cannot be debated is never bought; a failed one is replaced "
                      "by the next candidate"),
    "P3_PROPORTIONS": "balanced: minimum variance between the destinations (inverse volatility when unstable); goal-focused: fit-score-tilted weights; each capped at the weight cap and the order-size limit",
    "P3_BUDGET": "buys use cash and new cash above the level's cash reserve plus the money from this portfolio's sales; whole lots with fees, cash exact in paisa",
    "P3_TURNOVER": ("the value of every buy and every sale together is at most ADVISOR_PORTFOLIO_TURNOVER_MAX of equity before the trades; rule "
                    "fixes are taken first (scaled down if they alone exceed it), then debate sales, goal moves and buys"),
    "P3_BAND_RETRY": STOCK_RULES["Q2_BAND_RETRY"],
    "P3_RANK_TRADES": ("trades that need a debate (every buy) are ranked by size; at most K new debates run (ADVISOR_PORTFOLIO_K_INTERACTIVE or "
                       "_K_DEEP; stored runs do not count)"),
    "P3_NOT_CHECKED": "a trade whose debate has not run is 'not yet fully checked': listed with its size, left out of the candidate portfolio shown and of the recommendation",
    "P3_OUTCOMES": ("80 % bootstrap range of the whole portfolio over the horizon and the chance of a loss, today's fees and the selling fees at the "
                    "end included; the stock part is held at today's weights each day (constant mix)"),
    "P3_RECOMMEND": ("the recommended portfolio: not above the band (and every trade in it checked); then the one that leaves the fewest rule "
                     "breaches, then the highest goal fit, then the smallest turnover; none if every candidate is above the band"),
    "P3_COUNTERFACTUAL": "the candidates are rebuilt with the holdings' debates removed and with their directions flipped; whether the recommendation changes is stored",
}


class PortfolioInputError(ValueError):
    """The request cannot be answered from the data (as_of not a trading day, a holding with no price, a view dated after as_of ...)."""


class PortfolioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date
    horizon: Horizon
    risk_level: str = Field(description="for this question: conservative / moderate / aggressive (app names Conservative / Balanced / Growth are mapped)")
    goal: str = Field(description="for this question: preserve / income / growth / stability / balanced")
    holdings: list[HoldingIn] = Field(default_factory=list, max_length=200)
    cash_pkr: float = Field(0.0, ge=0)
    new_cash_pkr: float = Field(0.0, ge=0)
    review: Review = "interactive"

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

    @model_validator(mode="after")
    def _unique(self) -> "PortfolioRequest":
        seen = [h.ticker for h in self.holdings]
        dup = sorted({t for t in seen if seen.count(t) > 1})
        if dup:
            raise ValueError(f"each ticker may appear once in holdings; repeated: {', '.join(dup)}")
        if self.cash_pkr + self.new_cash_pkr <= 0 and not any(h.lots > 0 for h in self.holdings):
            raise ValueError("there is nothing to review: no cash, no new cash and no holding with lots")
        return self


class IntakeQuestion(BaseModel):
    """A question the app asks before a review can run (P3_INTAKE). No model is called for it."""
    field: str
    text: str
    options: list[str] = Field(default_factory=list)
    note: str = ""


class Flag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Literal["over_cap", "illiquid", "correlated_pair_over_cap", "high_risk_share", "fails_goal_filter", "stale_price", "not_scored",
                  "debate_down", "not_debatable", "proxy_group_over_sector_cap"]
    text: str
    attention: bool                 # True: the holding needs attention; False: shown for information only (the proxy, not debatable)


class HoldingDiagnosis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    name: str
    lots: int
    shares: int
    price_pkr: float
    price_date: date
    price_source: str
    stale: bool
    value_pkr: float
    weight: float                   # of equity
    cap: float                      # the level's max_weight
    over_cap: bool
    avg_cost_pkr: float
    unrealised_pkr: float
    unrealised_pct: float
    scorecard_id: str | None
    fit_score: float | None
    goal_filter_passed: bool | None
    goal_filter_reason: str | None
    volatility_250_pct: float | None
    risk_share: float | None        # share of the portfolio's variance this holding carries (Euler contribution), None when not measurable
    correlated_with: list[str]      # holdings correlated above the level's max_correlation
    max_corr_with_holdings: float | None
    sector_proxy: str               # the proxy group label, always with "proxy" in it
    median_value_20_pkr: float | None
    can_debate: bool
    evidence_depth: str
    debate: DebateView | None       # a stored debate at the advisor's level, if any
    debate_row: str                 # down_confident / up_confident / weak (the Q2 rows)
    flags: list[Flag]
    needs_attention: bool


class PairInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    a: str
    b: str
    correlation: float
    weight: float                   # combined weight of the pair
    cap: float                      # the level's pair_max_weight
    over_cap: bool


class ProxyGroupInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group: str                      # label, "proxy" in it
    tickers: list[str]
    weight: float
    sector_cap: float               # the level's sector_max_weight (applied to a proxy group for information only)
    over_cap: bool


class PortfolioDiagnosis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    equity_pkr: float
    cash_pkr: float                 # cash + new cash
    cash_weight: float
    cash_reserve: float             # the level's reserve
    holdings_count: int
    max_stocks: int
    risk: OptionRisk | None
    risk_note: str | None
    band_label: str | None
    pairs: list[PairInfo]
    proxy_groups: list[ProxyGroupInfo]
    proxy_note: str
    hhi: float | None               # concentration of the stock part (sum of squared weights)
    fit_before: float | None
    attention: list[str]            # tickers that need attention
    ok_count: int
    breaches: list[str]             # plain sentences: every rule the portfolio breaks now
    source: str


class PortfolioTrade(Trade):
    rule: str                       # the rule that made it (P3_*)
    check: CheckKind                # how it is checked: rule fix, an existing debate view, a small move, or a debate still needed
    reason: str


class PendingTrade(BaseModel):
    """A trade of the proposal whose debate has not run yet: not yet fully checked, not in the candidate portfolio shown (P3_NOT_CHECKED)."""
    model_config = ConfigDict(extra="forbid")

    ticker: str
    side: Literal["buy", "sell"]
    lots: int
    shares: int
    value_pkr: float
    share_of_equity: float
    reason: str


class Destination(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    name: str
    kind: Literal["new", "add"]
    rank: int
    fit_score: float
    scorecard_id: str
    max_corr_with_holdings: float | None
    evidence_depth: str
    status: Literal["checked", "not_yet_checked", "rejected", "not_needed"]
    reason: str
    debate: DebateView | None = None


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: CandidateKind
    title: str
    recommended: bool = False
    trades: list[PortfolioTrade] = Field(default_factory=list)       # every trade of the portfolio shown (all checked)
    pending_trades: list[PendingTrade] = Field(default_factory=list)  # proposed, not yet fully checked: left out
    fees_pkr: float = 0.0
    turnover_pkr: float = 0.0
    turnover_pct: float = 0.0
    turnover_limit_pct: float = 0.0
    cash_after_pkr: float = 0.0
    weights_before: dict[str, float] = Field(default_factory=dict)
    weights_after: dict[str, float] = Field(default_factory=dict)
    risk: OptionRisk | None = None
    risk_note: str | None = None
    band_label: str | None = None
    band_retry: BandRetry | None = None
    outcomes: Outcomes | None = None
    chance_of_loss: float | None = None
    fit_after: float | None = None
    breaches_left: list[str] = Field(default_factory=list)
    destinations: list[Destination] = Field(default_factory=list)
    debate_ids: list[str] = Field(default_factory=list)
    scorecard_ids: list[str] = Field(default_factory=list)
    evidence_depth: dict[str, str] = Field(default_factory=dict)
    rules: list[str] = Field(default_factory=list)
    why: str = ""
    not_recommended_reason: str | None = None


class CounterfactualCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: Literal["removed", "flipped"]
    recommended: str | None         # the candidate kind recommended in this case
    changed: bool
    note: str


class Counterfactual(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recommended: str | None
    debated_holdings: list[str]     # the holdings whose debates were removed / flipped
    removed: CounterfactualCase
    flipped: CounterfactualCase
    depends_on_debate: bool
    note: str


class PortfolioPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str
    as_of: date
    risk_level: str
    goal: str
    horizon: str
    review: str
    price_source: str
    status: Literal["preliminary", "final"]
    final: bool
    to_debate: list[str]            # stocks whose trades still need a debate, largest trade first (P3_RANK_TRADES)
    trade_sizes: dict[str, float]   # ticker -> the largest proposed trade in it that needs a debate (PKR), the ranking used
    equity_pkr: float
    cash_pkr: float
    new_cash_pkr: float
    holdings: list[HoldingDiagnosis]
    diagnosis: PortfolioDiagnosis
    candidates: list[Candidate]
    recommended: str | None         # candidate id
    recommendation_reason: str
    counterfactual: Counterfactual | None = None
    not_scored: list[dict]
    assumptions: list[str]
    notes: list[str]
    warnings: list[str]
    some_picks_will_lose: str = SOME_PICKS_WILL_LOSE
    ai_warning: str = AI_WARNING
    trace: list[TraceEntry]
    rules: dict[str, str] = Field(default_factory=lambda: dict(PORTFOLIO_RULES))
