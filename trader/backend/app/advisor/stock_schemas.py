"""Input and output of Q2 Analysis as an advisor (advisor build plan B4a, docs/advisor/advisor-stock.md, D50). Plain data, no logic.

The rule ids in STOCK_RULES are the names every option and trace use (the candidate screens reuse the starter's R1_* ids and texts).
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.advisor.starter_schemas import AI_WARNING, RULES, SOME_PICKS_WILL_LOSE, DebateView, Horizon, Outcomes, TraceEntry
from app.portfolio.fees import Fees

Row = Literal["down_confident", "up_confident", "weak"]
OptionKind = Literal["exit_split", "sell_half_move", "keep_stop", "keep", "trim_to_cap", "move_to_candidate", "add_to_cap", "exit_breach"]

ROW_TEXT = {"down_confident": "the debate says down, confidently and faithfully",
            "up_confident": "the debate says up, confidently and faithfully",
            "weak": "no confident, faithful debate (abstained, contested, low faithfulness, low confidence, hold, or not debated yet)"}

OPTION_TITLE = {"exit_split": "Sell all of it and split the money between the best candidates",
                "sell_half_move": "Sell half and move it to the best candidate",
                "keep_stop": "Keep it, with a stop below the price",
                "keep": "Keep as it is",
                "trim_to_cap": "Trim it to the weight cap of your risk level",
                "move_to_candidate": "Move a small part to the least-correlated candidate",
                "add_to_cap": "Add to it, up to the weight cap",
                "exit_breach": "Sell all of it: it breaks a rule of your risk level"}

STOCK_RULES: dict[str, str] = {
    **{k: v for k, v in RULES.items() if k.startswith("R1_")},
    "Q2_HOLDINGS": "every holding is valued at its last close on or before as_of (the date is shown; an older one is flagged stale); equity = cash + new cash + holdings",
    "Q2_POSITION": "the stock's position: weight of equity vs the level's cap, unrealised gain or loss, correlation with the other holdings, rule breaches",
    "Q2_BREACH": "a rule breach: the stock's 20-day median traded value is below the level's minimum (it would not pass the level's liquidity screen)",
    "Q2_DEBATE_ROW": ("the row of the rules table: down_confident = final direction down, not abstained, not contested, composite >= "
                      "ADVISOR_STOCK_COMPOSITE_MIN and confidence >= SELL_CONFIDENCE_MIN; up_confident = the same with up and BUY_CONFIDENCE_MIN; "
                      "weak = anything else, including no debate"),
    "Q2_FULL_SALE_GUARD": "a full sale is offered only on a confident, faithful 'down' or a rule breach (do no harm)",
    "Q2_CAND_HELD": "the stock asked about and the stocks already held are not candidates",
    "Q2_CAND_CORRELATION": "a candidate whose daily-return correlation with any holding (or the stock) is above the level's max_correlation, or unknown, is skipped",
    "Q2_CAND_TOP": "the top ADVISOR_STOCK_CANDIDATES candidates by the goal's fit score (a fit score, not a return forecast)",
    "Q2_CAND_DEBATABLE": "of those, only debatable stocks (app/data/universe.json) can be destinations",
    "Q2_CAND_DEBATE": ("a candidate is offered as a destination only if its debate is not down, not contested, not abstained and its composite is "
                       ">= ADVISOR_STOCK_COMPOSITE_MIN; at most ADVISOR_STOCK_DESTINATIONS are offered"),
    "Q2_EXIT_SPLIT": "sell all of the stock; the proceeds go to the offered destinations in minimum-variance proportions, each capped at the weight cap",
    "Q2_SELL_HALF": "sell half of the lots (rounded down); the proceeds go to the best offered destination, capped at the weight cap",
    "Q2_KEEP_STOP": "keep the position, with a stop at the close minus the level's stop_atr_mult x ATR(14)",
    "Q2_KEEP": "keep as it is (no trade)",
    "Q2_TRIM": "sell just enough lots to bring the stock to the level's weight cap; the proceeds stay in cash",
    "Q2_MOVE": "move ADVISOR_STOCK_MOVE_SHARE of the position into the offered destination least correlated with the holdings",
    "Q2_ADD": "buy more, up to the weight cap, from cash and new cash above the level's cash reserve, within the order-size limit",
    "Q2_EXIT_BREACH": "on a rule breach only: sell all of the stock; the proceeds go to the offered destinations as in Q2_EXIT_SPLIT, or stay in cash",
    "Q2_REINVEST_ONLY_PROCEEDS": "a sell-and-move option invests only the sale's proceeds; existing cash is never spent by it",
    "Q2_LOTS_FEES": "every trade is in whole lots with the fees of fees.py (rates TO CONFIRM); cash is exact in paisa",
    "Q2_BAND": "the portfolio after the option: volatility and worst drawdown on the holdings' joint daily returns, labelled against the band",
    "Q2_BAND_RETRY": ("an option that buys and lands above the band is retried once with its buys scaled down (in 5 % steps) to aim at "
                      "ADVISOR_STARTER_VOL_RETRY_SHARE of the band's upper edges; the rest stays in cash; still above: shown greyed, never recommended"),
    "Q2_OUTCOMES": "80 % bootstrap range of the whole portfolio's outcome over the horizon and the chance of a loss, today's fees and the selling fees at the end included",
    "Q2_RECOMMEND": ("the recommended option: available, not waiting for a debate, not above the band; then the one that leaves no weight-cap breach; "
                     "then the highest goal fit of the stock part; then the smallest turnover"),
    "Q2_COUNTERFACTUAL": "the options are rebuilt with the stock's debate removed and with its direction flipped; whether the recommendation changes is stored",
}


class StockInputError(ValueError):
    """The request cannot be answered from the data (as_of not a trading day, a holding with no price, a view dated after as_of ...)."""


class HoldingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    lots: int = Field(ge=0)
    avg_cost_pkr: float = Field(gt=0, description="average cost per share, PKR")

    @field_validator("ticker")
    @classmethod
    def _t(cls, v: str) -> str:
        v = (v or "").strip().upper()
        if not v:
            raise ValueError("a holding needs a ticker")
        return v


class StockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    as_of: date
    horizon: Horizon
    risk_level: str = Field(description="conservative / moderate / aggressive (app names Conservative / Balanced / Growth are mapped)")
    goal: str = Field(description="preserve / income / growth / stability / balanced")
    holdings: list[HoldingIn] = Field(default_factory=list, max_length=200)
    cash_pkr: float = Field(0.0, ge=0)
    new_cash_pkr: float = Field(0.0, ge=0)

    @field_validator("ticker")
    @classmethod
    def _t(cls, v: str) -> str:
        v = (v or "").strip().upper()
        if not v:
            raise ValueError("ticker is required")
        return v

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
    def _unique(self) -> "StockRequest":
        seen = [h.ticker for h in self.holdings]
        dup = sorted({t for t in seen if seen.count(t) > 1})
        if dup:
            raise ValueError(f"each ticker may appear once in holdings; repeated: {', '.join(dup)}")
        if self.cash_pkr + self.new_cash_pkr <= 0 and not any(h.lots > 0 for h in self.holdings):
            raise ValueError("there is nothing to advise on: no cash, no new cash and no holding with lots")
        return self


class HoldingValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    lots: int
    shares: int
    price_pkr: float
    price_date: date
    price_source: str
    stale: bool                    # the last close is older than as_of
    value_pkr: float
    weight: float                  # of equity
    avg_cost_pkr: float
    unrealised_pkr: float
    unrealised_pct: float
    scorecard_id: str | None
    fit_score: float | None


class Position(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    name: str
    held: bool
    lots: int
    shares: int
    price_pkr: float
    price_date: date
    price_source: str
    traded_on_as_of: bool
    value_pkr: float
    weight: float
    cap: float                     # the level's max_weight
    over_cap: bool
    avg_cost_pkr: float | None
    unrealised_pkr: float | None
    unrealised_pct: float | None
    max_corr_with_holdings: float | None
    breaches: list[str]
    scorecard_id: str | None
    fit_score: float | None
    evidence_depth: str
    can_debate: bool
    atr_14_pkr: float | None
    median_value_20_pkr: float | None


class StockDebate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    view: DebateView | None
    row: Row
    row_text: str
    reason: str


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    name: str
    rank: int                      # among the candidates after the screens, the goal filter and the correlation check (1 = best fit)
    fit_score: float
    scorecard_id: str
    max_corr_with_holdings: float | None
    can_debate: bool
    evidence_depth: str
    status: Literal["offered", "rejected", "not_debated_yet", "not_debatable", "not_needed"]
    reason: str
    debate: DebateView | None = None


class Trade(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    side: Literal["buy", "sell"]
    lots: int
    shares: int
    price_pkr: float
    price_date: date
    price_source: str
    value_pkr: float
    fees: Fees
    cash_effect_pkr: float         # + for a sale (value - fees), - for a purchase (value + fees)


class OptionRisk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    volatility_pct: float
    worst_drawdown_1y_pct: float
    days: int
    first_date: date
    last_date: date
    source: str
    band: dict


class StopInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stop_price_pkr: float
    atr_14_pkr: float
    atr_mult: float
    distance_pct: float
    price_date: date
    source: str
    note: str


class BandRetry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    used: bool
    scale: float
    before_label: str
    after_label: str | None
    reason: str


class Option(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: OptionKind
    title: str
    row: Row
    available: bool
    not_available_reason: str | None = None
    waiting_for: list[str] = Field(default_factory=list)       # stocks whose debate this option still needs ("waiting for the full check")
    recommended: bool = False
    trades: list[Trade] = Field(default_factory=list)
    fees_pkr: float = 0.0
    turnover_pkr: float = 0.0
    cash_after_pkr: float = 0.0
    weights_before: dict[str, float] = Field(default_factory=dict)   # ticker -> share of equity; "CASH" for cash
    weights_after: dict[str, float] = Field(default_factory=dict)
    risk: OptionRisk | None = None
    risk_note: str | None = None
    band_label: str | None = None
    outcomes: Outcomes | None = None
    chance_of_loss: float | None = None
    fit_after: float | None = None
    leaves_cap_breach: bool = False
    stop: StopInfo | None = None
    band_retry: BandRetry | None = None
    debate_ids: list[str] = Field(default_factory=list)
    scorecard_ids: list[str] = Field(default_factory=list)
    evidence_depth: dict[str, str] = Field(default_factory=dict)
    rules: list[str] = Field(default_factory=list)
    why: str = ""


class CounterfactualCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: Literal["removed", "flipped"]
    view: DebateView | None
    row: Row
    recommended: str | None        # the option kind recommended in this case
    changed: bool
    note: str


class Counterfactual(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recommended: str | None        # the option kind recommended with the real debate
    removed: CounterfactualCase
    flipped: CounterfactualCase
    depends_on_debate: bool
    note: str


class StockPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str
    as_of: date
    ticker: str
    risk_level: str
    goal: str
    horizon: str
    price_source: str
    status: Literal["preliminary", "final"]
    final: bool
    to_debate: list[str]
    equity_pkr: float
    cash_pkr: float
    new_cash_pkr: float
    holdings: list[HoldingValue]
    position: Position
    debate: StockDebate
    candidates: list[Candidate]
    candidate_skips: list[dict]
    exclusions_count: dict[str, int]
    options: list[Option]
    recommended: str | None         # option id
    recommendation_reason: str
    counterfactual: Counterfactual | None = None
    fit_before: float | None
    not_scored: list[dict]
    assumptions: list[str]
    notes: list[str]
    some_picks_will_lose: str = SOME_PICKS_WILL_LOSE
    ai_warning: str = AI_WARNING
    trace: list[TraceEntry]
    rules: dict[str, str] = Field(default_factory=lambda: dict(STOCK_RULES))
