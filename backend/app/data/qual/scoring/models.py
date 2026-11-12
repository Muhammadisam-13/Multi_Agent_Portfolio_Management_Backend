"""What the scoring step stores per event (Prompt 4b). Nothing here depends on an as_of: expected moves, decay and the daily
summary are attached when a card is read for a date (app/signals), from calibration(as_of)."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.data.qual.scoring.events import ClassifiedBy, EventType


class ScorerScore(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scorer: str                                   # rules | lexicon | lm | llm | finbert
    direction: float | None = Field(default=None, ge=-1, le=1)     # None = the scorer abstained
    magnitude: int | None = Field(default=None, ge=1, le=3)
    detail: str = ""
    numbers: dict[str, float] = Field(default_factory=dict)


class SourceOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    url: str | None = None
    published: date | None = None                 # the day this report appeared
    fetched: date | None = None                   # the UTC day we first fetched it (None when not recorded)


class ScoredEvent(BaseModel):
    """One scored event of one source item. A results filing with a payout gives two (results, dividend_or_bonus)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str                                      # "<source item id>|<event type>", unique
    source_item_id: str
    ticker: str
    date: date                                    # the day the item became public (its EvidenceItem date)
    published_at: datetime | None = None
    effective_day: date                           # first PSX close at which it could have been traded on (timing rule)
    kind: str
    source: str
    event_type: EventType
    rule: str
    classified_by: ClassifiedBy
    outcome: str | None = None                    # results: beat | miss | inline; dividends: raised | same | cut
    title: str
    scored_text: str                              # exactly what the scorers saw
    summary: str                                  # our own words, one line
    quote: str | None = None                      # at most the source's quote_chars of scored_text, or None
    direction: float = Field(ge=-1, le=1)
    magnitude: int = Field(ge=1, le=3)
    relevance: float = Field(ge=0, le=1)
    credibility: float = Field(ge=0, le=1)
    novelty: float = Field(ge=0, le=1)
    linked_to: str | None = None                  # key of the earlier event this repeats or belongs to
    uncertainty: float = Field(ge=0, le=1)
    disagreement: float = Field(ge=0, le=1)
    scores: tuple[ScorerScore, ...] = ()
    flags: tuple[str, ...] = ()
    sources: tuple[SourceOut, ...] = ()

    @property
    def weight(self) -> float:
        """relevance x credibility x novelty, lowered by scorer disagreement (x (1 - 0.5 disagreement)); decay is added at read time."""
        return self.relevance * self.credibility * self.novelty * (1 - 0.5 * self.disagreement)

    def score_dict(self) -> dict[str, float | None]:
        return {s.scorer: s.direction for s in self.scores}
