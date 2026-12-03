"""The risk questionnaire and what a risk level sets (Prompt 8, docs/portfolio.md, D38).

Eight short plain-language questions, each answered with one option scored 0 to 3. The total (0 to 24) maps to a level:
    0 to 9 conservative, 10 to 16 moderate, 17 to 24 aggressive.
Two safety rules come after the total (they can only LOWER the level):
    * "I cannot afford to lose any of this money" (loss tolerance option 0) makes the level conservative;
    * "Sell everything" after a 10 % fall (reaction option 0) caps the level at moderate.
The target-realism question scores a REALISTIC expectation higher (a high expectation is not tolerance for risk) and an unrealistic one adds a warning.

EVERYTHING HERE IS OUR ASSUMPTION, not a regulatory or industry standard: the questions, the points, the cut-offs and every number in LEVELS. Change them
here and in docs/portfolio.md together.
"""

from dataclasses import asdict, dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

RiskLevel = Literal["conservative", "moderate", "aggressive"]
ExperienceLevel = Literal["beginner", "intermediate", "expert"]


@dataclass(frozen=True)
class Question:
    id: str
    text: str
    options: tuple[str, ...]          # option k scores k points


QUESTIONS: tuple[Question, ...] = (
    Question("loss_tolerance", "How much of this money could you lose without it hurting your daily life?",
             ("None of it", "Up to 5 %", "Up to 15 %", "More than 15 %")),
    Question("time_horizon", "When might you need this money back?",
             ("Within a month", "Within a year", "In one to three years", "Not for more than three years")),
    Question("experience", "How much have you invested in shares before?",
             ("Never", "A little, through a fund or a friend", "I have traded shares myself for a while", "I trade shares often and follow the market")),
    Question("reaction_to_fall", "A stock you bought falls 10 % in a week. What would you most likely do?",
             ("Sell everything", "Sell some", "Wait and do nothing", "Buy more")),
    Question("income_stability", "How steady is your income?",
             ("I have no regular income", "It changes a lot", "Mostly steady", "Steady, with savings for emergencies")),
    Question("share_of_savings", "What share of your savings is this money?",
             ("Almost all of it", "More than half", "A quarter to a half", "Less than a quarter")),
    Question("goal", "What is your main goal with this money?",
             ("Keep it safe", "Earn a little more than a bank deposit", "Grow it over time", "Grow it as fast as possible, accepting large swings")),
    Question("target_realism", "What return do you expect from a few days of trading?",
             ("More than 5 % every week", "About 2 to 5 % a week", "About 0.5 to 2 % a week, with losing weeks", "I do not expect a fixed return; some weeks lose")),
)
QUESTION_IDS = tuple(q.id for q in QUESTIONS)
CUTOFFS = ((9, "conservative"), (16, "moderate"), (24, "aggressive"))       # highest total of each level


@dataclass(frozen=True)
class RiskParams:
    """What a level sets. Weights and reserves are shares of total equity (cash + holdings at the last close)."""

    level: str
    max_weight: float                 # largest weight of one stock
    max_stocks: int                   # most stocks held at once (the profile's own maximum can only lower it)
    stop_atr_mult: float              # stop distance = this x ATR(14)
    min_liquidity_pkr: float          # 20-day median traded value below this: excluded
    cash_reserve: float               # share of equity kept in cash
    max_correlation: float            # two stocks whose daily returns correlate above this are a "correlated pair"
    pair_max_weight: float            # combined weight of a correlated pair
    sector_max_weight: float          # combined weight of one sector
    vol_band: tuple[float, float]     # daily volatility (20-day, %) the level is comfortable with

    def as_dict(self) -> dict:
        return asdict(self)


LEVELS: dict[str, RiskParams] = {
    "conservative": RiskParams("conservative", max_weight=0.10, max_stocks=5, stop_atr_mult=1.5, min_liquidity_pkr=100_000_000, cash_reserve=0.20,
                               max_correlation=0.6, pair_max_weight=0.15, sector_max_weight=0.25, vol_band=(0.0, 1.5)),
    "moderate": RiskParams("moderate", max_weight=0.15, max_stocks=8, stop_atr_mult=2.0, min_liquidity_pkr=50_000_000, cash_reserve=0.10,
                           max_correlation=0.7, pair_max_weight=0.225, sector_max_weight=0.35, vol_band=(0.0, 2.5)),
    "aggressive": RiskParams("aggressive", max_weight=0.25, max_stocks=10, stop_atr_mult=2.5, min_liquidity_pkr=20_000_000, cash_reserve=0.05,
                             max_correlation=0.8, pair_max_weight=0.375, sector_max_weight=0.50, vol_band=(0.0, 4.0)),
}


def params_for(level: str) -> RiskParams:
    if level not in LEVELS:
        raise ValueError(f"unknown risk level {level!r}; use one of {', '.join(LEVELS)}")
    return LEVELS[level]


class QuestionnaireAnswers(BaseModel):
    """One option index (0 to 3) per question id."""

    model_config = ConfigDict(extra="forbid")

    answers: dict[str, int] = Field(description="question id -> option index 0..3")

    @field_validator("answers")
    @classmethod
    def _complete(cls, v: dict[str, int]) -> dict[str, int]:
        unknown = sorted(set(v) - set(QUESTION_IDS))
        missing = [q for q in QUESTION_IDS if q not in v]
        if unknown:
            raise ValueError(f"unknown question ids: {', '.join(unknown)}")
        if missing:
            raise ValueError(f"every question needs an answer; missing: {', '.join(missing)}")
        for k, x in v.items():
            if not isinstance(x, int) or not 0 <= x <= 3:
                raise ValueError(f"answer to {k} must be an option index 0 to 3, got {x!r}")
        return v


class RiskScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int
    max_total: int = 24
    points: dict[str, int]
    level_by_total: RiskLevel
    level: RiskLevel
    rules_applied: list[str]
    warnings: list[str]
    experience_level: ExperienceLevel
    params: dict
    note: str = "The questions, points, cut-offs and the settings of each level are our own assumptions (docs/portfolio.md), not a standard."


def experience_from(option: int) -> ExperienceLevel:
    return "beginner" if option <= 1 else "intermediate" if option == 2 else "expert"


def score(answers: dict[str, int]) -> RiskScore:
    a = QuestionnaireAnswers(answers=answers).answers
    total = sum(a.values())
    by_total: str = next(level for top, level in CUTOFFS if total <= top)
    level, rules, warnings = by_total, [], []
    if a["loss_tolerance"] == 0:
        level = "conservative"
        rules.append("you cannot afford to lose any of this money: the level is conservative whatever the total")
    if a["reaction_to_fall"] == 0 and level == "aggressive":
        level = "moderate"
        rules.append("you would sell everything after a 10 % fall: the level is capped at moderate")
    if a["target_realism"] <= 1:
        warnings.append("Returns of 2 % or more every week are rare and come with large losses in other weeks; the app checks your target against history.")
    if a["time_horizon"] == 0:
        warnings.append("Money you may need within a month should not be in shares at all; prices can fall for longer than that.")
    return RiskScore(total=total, points=dict(a), level_by_total=by_total, level=level, rules_applied=rules, warnings=warnings,   # type: ignore[arg-type]
                     experience_level=experience_from(a["experience"]), params=params_for(level).as_dict())


def questions_out() -> list[dict]:
    return [{"id": q.id, "text": q.text, "options": [{"index": i, "text": t} for i, t in enumerate(q.options)]} for q in QUESTIONS]
