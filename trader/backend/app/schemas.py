"""Shared data contract: evidence, as-of bundles and predictions.

Based on EvidenceItem / EvidenceBundle in Multi_Agent_Portfolio_Management_Backend/mizan/schemas.py (frozen dataclasses
there; Pydantic v2 here, with `market`, a fixed `kind` list and numeric fields added). The agents, the faithfulness
layer, the portfolio builder and the testkit all depend on these fields: change them only on purpose, and log it in
docs/decisions.md.

Hard rules enforced here (CLAUDE.md), so a bundle that breaks them cannot be constructed:
  1. No look-ahead: every item in a bundle is dated on or before the bundle's as_of.
  2. Ticker isolation: a bundle holds only its own ticker's items plus market-level (MACRO) items.
"""

from datetime import date, datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Exchanges we serve. Add a code here (and its loaders) to support another market.
Market = Literal["PSX"]

# Ticker used for market-level / economy-wide items (oil, VIX, KSE-100, policy rate ...), as in mizan.
MACRO = "MACRO"

EvidenceKind = Literal[
    "price", "indicator", "fundamental", "news", "announcement", "filing",
    "insider", "social", "macro", "qual_score",
    "tone", "flow",              # D29: daily global news tone (GDELT) and investor-flow series; both numeric, MACRO or per ticker
]

PKT = timezone(timedelta(hours=5))   # Pakistan has no daylight saving time

Direction = Literal["up", "down", "flat"]


def _plain_date(value: object, field_name: str) -> object:
    # datetime is a subclass of date; reject it so a time of day never sneaks into as-of comparisons
    if isinstance(value, datetime):
        raise ValueError(f"{field_name} must be a date without a time, got a datetime")
    return value


_Date = date      # the field named `date` below would shadow the type inside a class body


class SourceRef(BaseModel):
    """One place a de-duplicated event was reported (D29): the first one is the item's own source."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str
    url: str | None = None
    title: str | None = None
    date: _Date | None = None


class EvidenceItem(BaseModel):
    """One dated, sourced piece of evidence that agents can cite by id."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)            # stable and unique, so agents can cite it and perturbations can target it
    ticker: str = Field(min_length=1)        # exchange symbol, upper case, e.g. "OGDC"; MACRO for market-level items
    market: Market = "PSX"
    source: str = Field(min_length=1)        # e.g. "psx_dps", "psxdata", "sbp_easydata", "fred"
    source_url: str | None = None
    kind: EvidenceKind
    date: date                               # date the information became public; the no-look-ahead rule uses it
    text: str                                # what the agents are shown
    value: float | None = None               # the main number, when there is one (close price, EPS, a score ...)
    values: dict[str, float] | None = None   # named numbers of a summary item (indicators: rsi_14, atr_14 ...); see D25
    sentiment: float | None = Field(default=None, ge=-1, le=1)
    credibility: float | None = Field(default=None, ge=0, le=1)
    # D29, qualitative items. All optional, so earlier items are unchanged.
    published_at: datetime | None = None     # when the source published it, timezone-aware (Pakistan time); `date` is its PKT day
    category: str | None = None              # the source's own label (PSX tab "Financial Results", "Board Meetings", "Others")
    matched_alias: str | None = None         # why a news item was linked to this ticker (the alias or ticker that matched)
    details: dict[str, str | float | int | bool | None] | None = None   # structured facts: eps, ex_dividend_date, book_closure_start ...
    sources: tuple[SourceRef, ...] | None = None    # every report of a de-duplicated event (first = this item's own source)

    def visible_on(self, as_of: date) -> "EvidenceItem":
        """The item as it could be known on `as_of` (final review, 2026-11-14). A de-duplicated event lists every report of it in `sources`, also
        repeats posted on LATER days (PSX re-posts a notice), and `details` count them (`reports`, `merged_ids`); a PSX tag such as REVOKED was seen
        when the page was fetched, not when the notice was posted. On an earlier as_of none of that was known, so it is removed here."""
        refs = self.sources or ()
        details = dict(self.details) if self.details else None
        changed = False
        if refs and any(r.date is not None and r.date > as_of for r in refs):
            keep = [k for k, r in enumerate(refs) if r.date is None or r.date <= as_of]
            merged = str((details or {}).get("merged_ids") or "").split(",")
            refs = tuple(refs[k] for k in keep)
            if details is not None:
                details["reports"] = len(refs)
                ids = [merged[k - 1] for k in keep if k >= 1 and k - 1 < len(merged) and merged[k - 1]]
                if ids:
                    details["merged_ids"] = ",".join(ids)
                else:
                    details.pop("merged_ids", None)
            changed = True
        tag = "psx_tags_seen_at_fetch_not_at_posting"
        fetched = str((details or {}).get("fetched_utc") or "")[:10]
        if details is not None and tag in details and (not fetched or as_of.isoformat() < fetched):
            details.pop(tag)
            changed = True
        if not changed:
            return self
        return self.model_copy(update={"sources": refs or None, "details": details})

    @field_validator("published_at")
    @classmethod
    def _published_at_aware(cls, v: datetime | None) -> datetime | None:
        if v is not None and v.tzinfo is None:
            raise ValueError("published_at must carry a time zone (use Pakistan time, UTC+05:00)")
        return v

    @model_validator(mode="after")
    def _not_dated_before_publication(self) -> "EvidenceItem":
        # An item cannot be dated earlier than the day it was published (that would be look-ahead the other way round).
        if self.published_at is not None and self.published_at.astimezone(PKT).date() > self.date:
            raise ValueError(f"item {self.id} is dated {self.date} but was published {self.published_at.isoformat()}")
        return self

    @field_validator("date", mode="before")
    @classmethod
    def _date_not_datetime(cls, v: object) -> object:
        return _plain_date(v, "date")

    @field_validator("id")
    @classmethod
    def _id_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("id must not be blank")
        return v

    @field_validator("ticker")
    @classmethod
    def _ticker_upper(cls, v: str) -> str:
        if v != v.upper() or v != v.strip():
            raise ValueError(f"ticker must be upper case without spaces, got {v!r}")
        return v


class EvidenceBundle(BaseModel):
    """The evidence for one ticker as it was known on `as_of`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ticker: str = Field(min_length=1)
    market: Market = "PSX"
    as_of: date
    items: tuple[EvidenceItem, ...] = ()

    @field_validator("as_of", mode="before")
    @classmethod
    def _as_of_not_datetime(cls, v: object) -> object:
        return _plain_date(v, "as_of")

    @model_validator(mode="after")
    def _enforce_rules(self) -> "EvidenceBundle":
        if self.ticker != self.ticker.upper() or self.ticker == MACRO:
            raise ValueError(f"bundle ticker must be an upper-case stock symbol, got {self.ticker!r}")
        seen: set[str] = set()
        for item in self.items:
            if item.id in seen:
                raise ValueError(f"duplicate evidence id in bundle: {item.id}")
            seen.add(item.id)
            if item.date > self.as_of:
                raise ValueError(f"look-ahead: item {item.id} is dated {item.date}, after as_of {self.as_of}")
            later = [s.date for s in (item.sources or ()) if s.date is not None and s.date > self.as_of]
            if later:
                raise ValueError(f"look-ahead: item {item.id} lists a report dated {max(later)}, after as_of {self.as_of} (use item.visible_on(as_of))")
            if item.ticker not in (self.ticker, MACRO):
                raise ValueError(f"ticker isolation: item {item.id} belongs to {item.ticker}, not {self.ticker}")
            if item.market != self.market:
                raise ValueError(f"item {item.id} is from market {item.market}, bundle is {self.market}")
        return self

    def ids(self) -> set[str]:
        return {i.id for i in self.items}


class Prediction(BaseModel):
    """One forecast for one ticker over a horizon. Used by the app and by the testkit, so both are scored the same way."""

    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(min_length=1)
    market: Market = "PSX"
    as_of: date
    horizon_days: int = Field(ge=0)          # trading days; 0 = intraday
    direction: Direction
    expected_move_pct: float                 # expected AVERAGE % move over the horizon, before fees
    range_low_pct: float
    range_high_pct: float
    confidence: float = Field(ge=0, le=1)
    abstained: bool = False                  # True: "hold: not enough reliable evidence"
    cited_ids: list[str] = Field(default_factory=list)

    @field_validator("as_of", mode="before")
    @classmethod
    def _as_of_not_datetime(cls, v: object) -> object:
        return _plain_date(v, "as_of")

    @model_validator(mode="after")
    def _check_consistency(self) -> "Prediction":
        if not (self.range_low_pct <= self.expected_move_pct <= self.range_high_pct):
            raise ValueError(f"expected_move_pct {self.expected_move_pct} must lie within "
                             f"[{self.range_low_pct}, {self.range_high_pct}]")
        if not self.abstained and not self.cited_ids:
            raise ValueError("a prediction that does not abstain must cite at least one evidence id")
        return self
