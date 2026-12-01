"""The profile and the portfolio suggestion (Prompt 8, D38). Every number of a suggestion is dated (`as_of`, the windows' dates) and sourced (`snapshot`,
evidence ids); every suggestion carries the standing notice."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.portfolio.fees import Fees
from app.portfolio.risk import ExperienceLevel, RiskLevel
from app.schemas import Prediction

NOTICE = "This is AI. It can be wrong and you can lose money. Decision support and paper trading, not financial advice."
AVERAGES_NOTE = "Returns are historical averages and ranges, fees included; they are not forecasts, and some picks will lose."
HORIZONS = (1, 2, 5)
ActionKind = Literal["BUY", "SELL", "TRIM", "HOLD", "NO ACTION"]
SHARIAH_MESSAGE = ("Shariah filter: stored but switched off. No verified list of Shariah-compliant stocks is in the data sources, so the suggestion does "
                   "NOT filter by it. Provide a verified list to switch it on.")
NOT_MODELLED = ["capital-gains tax", "intraday trading (daily data only; horizons are 1, 2 or 5 trading days)", "the Shariah filter (no verified list)",
                "slippage (fills at the next open as printed)", "market impact of the order", "cash dividends", "short selling"]


class Holding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(min_length=1, max_length=12)
    quantity: int = Field(gt=0)
    avg_buy_price: float = Field(gt=0)
    buy_date: date | None = None

    @field_validator("ticker")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.strip().upper()


class Profile(BaseModel):
    """One local user (no accounts). Capital is the cash available in PKR; holdings are on top of it."""

    model_config = ConfigDict(extra="forbid")

    capital_pkr: float = Field(100_000, ge=0)
    horizon_days: Literal[1, 2, 5] = 2
    target_return_pct: float = Field(0.5, ge=0, le=50, description="the return you aim for over the horizon, after fees")
    max_loss_per_trade_pct: float = Field(1.0, gt=0, le=20, description="planned loss at the stop of one trade, % of capital")
    max_loss_per_day_pct: float = Field(2.0, gt=0, le=50, description="planned losses of all stops in one day, % of capital")
    questionnaire_answers: dict[str, int] | None = None
    risk_level: RiskLevel = "moderate"
    experience_level: ExperienceLevel = "beginner"
    sectors_to_avoid: list[str] = Field(default_factory=list)
    max_stocks: int = Field(5, ge=1, le=25)
    shariah_only: bool = False          # stored; the filter stays off until a verified compliant-stock list exists (SHARIAH_MESSAGE)
    holdings: list[Holding] = Field(default_factory=list)
    updated_at: datetime | None = None


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    evidence_ids: list[str] = Field(default_factory=list)


class HistoryStats(BaseModel):
    """What the stock did in the past windows of this horizon (dated, from the snapshot). Frequencies, not forecasts."""

    model_config = ConfigDict(extra="forbid")

    horizon_days: int
    window_first: date | None
    window_last: date | None
    baserate_id: str | None                # the BASERATE item with the same distribution (cited)
    n_windows: int
    n_left_out: int
    p10_pct: float | None
    median_pct: float | None
    p90_pct: float | None
    mean_pct: float | None
    share_up: float | None
    # the path walk: entry at the next open, stop k x ATR(14) of that day, target = your target + round-trip fees, stop first on a tie
    n_paths: int
    share_target_first: float | None
    share_stop_first: float | None
    share_neither: float | None
    mean_net_return_pct: float | None
    p10_net_return_pct: float | None
    p90_net_return_pct: float | None
    mean_adverse_excursion_pct: float | None
    worst_adverse_excursion_pct: float | None
    source: str = ""                         # the snapshot's raw daily prices, and whether a BASERATE item with the same numbers exists
    note: str = ("close-to-close distribution = the base rate (closes as printed, before fees); the path walk enters at the next open and is net of "
                 "round-trip fees; windows overlap, so they are not independent")


class DebateSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["stored", "new", "none"]
    run_id: str | None = None
    reason: str = ""
    level: str | None = None
    template_versions: dict[str, str] = Field(default_factory=dict)
    template_note: str | None = None
    plain_prediction: Prediction | None = None
    final_prediction: Prediction | None = None
    plain_direction: str | None = None      # up | down | hold
    retried_direction: str | None = None
    final_direction: str | None = None
    contested: bool | None = None
    composite: float | None = None
    weakest: str | None = None
    scores: dict[str, float | None] = Field(default_factory=dict)     # every faithfulness check: its score, None when it was not available
    faithfulness: str | None = None          # one line
    note: str = ("the debate's expected move and range are its own numbers: they only decide whether the stock is a candidate; no return, size or "
                 "probability in this suggestion comes from them")
    link: str | None = None                  # API path of the run


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    sector: str
    action: ActionKind
    held_quantity: int = 0
    quantity: int = 0                        # shares to buy / sell (0 for HOLD and NO ACTION)
    reference_price: float | None = None
    reference_label: str = ""                # "last close on <as_of> (as printed by PSX)"
    stop_price: float | None = None
    stop_rule: str | None = None
    target_price: float | None = None
    target_rule: str | None = None
    order_value_pkr: float | None = None
    weight_after: float | None = None        # share of equity after the action
    planned_loss_at_stop_pkr: float | None = None
    binding_cap: str | None = None
    caps_shares: dict[str, float] = Field(default_factory=dict)
    fees: Fees | None = None
    history: HistoryStats | None = None
    debate: DebateSummary | None = None
    risk_fit: float | None = None
    reasons: list[Reason] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class Exclusion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    code: str                                # stale | limit | illiquid | order_too_large | sector | break | no_atr | max_stocks
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)


class Ranked(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str
    risk_fit: float
    liquidity: float
    volatility_fit: float
    diversification: float
    debated: bool


class PortfolioStats(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available: bool
    reason: str | None = None
    positions: dict[str, float] = Field(default_factory=dict)       # PKR value after the actions, at the reference prices
    equity_pkr: float = 0
    cash_after_pkr: float = 0
    n_draws: int = 0
    n_rows: int = 0
    n_distinct_windows: int = 0
    n_non_overlapping: int = 0
    first_date: str | None = None
    last_date: str | None = None
    block_days: int = 0
    seed: int = 0
    mean_pct: float | None = None
    median_pct: float | None = None
    p10_pct: float | None = None
    p90_pct: float | None = None
    share_loss: float | None = None
    p5_pnl_pkr: float | None = None
    share_reach_target: float | None = None
    share_days_over_daily_limit: float | None = None
    worst_day_pct_of_capital: float | None = None
    planned_loss_all_stops_pkr: float = 0
    daily_limit_pkr: float = 0
    note: str = ("Shares of re-sampled historical windows (block bootstrap, positions held to the end of the horizon, stops not applied, fees included, "
                 "return on equity incl. idle cash). The real sample is the distinct windows, not the draws.")


class PortfolioSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestion_id: str
    created_at: datetime
    as_of: date
    snapshot: str
    horizon_days: int
    level: str
    max_debates: int
    risk_level: str
    risk_params: dict
    profile: Profile
    equity_pkr: float
    capital_pkr: float
    actions: list[Action]
    exclusions: list[Exclusion]
    shortlist: list[Ranked]
    portfolio: PortfolioStats
    feasibility: str
    warnings: list[str]
    notice: str = NOTICE
    averages_note: str = AVERAGES_NOTE
    not_modelled: list[str] = Field(default_factory=lambda: list(NOT_MODELLED))
    assumptions: dict = Field(default_factory=dict)
    inputs_sha256: str = ""
    body_sha256: str = ""
    model_calls: int = 0
    outcome: dict | None = None

    def body(self) -> dict:
        """Everything that must be the same for the same inputs (no id, no clock, no outcome)."""
        return self.model_dump(mode="json", exclude={"suggestion_id", "created_at", "outcome", "body_sha256"})
