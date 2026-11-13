"""Signal cards (kind "qual_score") and the daily per-stock summary, built for an as_of at READ time (Prompt 4b).

A card is a stored ScoredEvent plus what depends on the date it is read for: the expected move from calibration(as_of) (never from
events that ended later), the time decay at as_of, and only the source reports dated on or before as_of. Card ids
(QS-PSX-<TICKER>-<YYYYMMDD>-<n>) come from an append-only map (data/cache/signals/card_ids.json), so a card keeps its id when
later items arrive for the same date.
"""

import json
import math
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.data.qual.registry import SOURCES
from app.data.qual.scoring.context import decay
from app.data.qual.scoring.models import ScoredEvent, ScorerScore, SourceOut
from app.signals.event_study import Calibration, bucket_of, expected_move
from app.schemas import MACRO, EvidenceItem, SourceRef

# Reliability of a card's expected move (D31). The 1-day horizon is the headline (the card's `value` and text); the 2- and 5-day labels are in
# `reliability_by_horizon`. The 20 is fixed here on purpose, whatever SIGNALS_MIN_CASES says.
RELIABILITY_MIN_CASES = 20
RELIABILITY_HEADLINE = "1d"
Reliability = Literal["supported", "weak", "no_history"]

EXPECTED_NOTE = ("average abnormal return (stock minus KSE-100, before fees) of earlier events of this type, measured from the first "
                 "close at which each could have been traded on; some of those events moved the other way")


class ExpectedMoveOut(BaseModel):
    mean_pct: float
    median_pct: float | None
    ci90_low_pct: float | None
    ci90_high_pct: float | None
    n_cases: int


def reliability_of(m: ExpectedMoveOut | None) -> Reliability:
    """"supported" only if the 90 % interval of the average excludes zero and the case count is at least 20; "weak" if the interval
    includes zero (touching it counts as including it); "no_history" if the count is under 20 or missing, or the interval is missing."""
    if m is None or m.n_cases < RELIABILITY_MIN_CASES or m.ci90_low_pct is None or m.ci90_high_pct is None:
        return "no_history"
    return "supported" if (m.ci90_low_pct > 0 or m.ci90_high_pct < 0) else "weak"


class SignalCard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: str = "qual_score"
    market: str = "PSX"
    ticker: str
    date: date
    effective_day: date
    event_type: str
    rule: str
    classified_by: str
    outcome: str | None
    summary: str
    quote: str | None
    direction: float
    magnitude: int
    relevance: float
    credibility: float
    novelty: float
    uncertainty: float
    disagreement: float
    decay: float
    weight: float                                  # relevance x credibility x novelty x (1 - 0.5 disagreement) x decay
    scores: dict[str, float | None]                # direction per scorer (None = abstained)
    scorer_details: list[ScorerScore]
    expected_move_pct: dict[str, ExpectedMoveOut] | None    # {"1d", "2d", "5d"}, or None: not enough history / MACRO
    n_cases: int
    calibration_key: str | None
    calibration_status: str
    calibration_as_of: date
    expected_move_note: str
    reliability: Reliability                       # of the 1-day expected move (D31); weak and no_history: evidence of WHAT HAPPENED, not of a direction
    reliability_by_horizon: dict[str, Reliability]
    attribution: list[str]                         # "Source: Dawn" when a Dawn report is among the sources (Dawn's permission, D31)
    sources: list[SourceOut]
    source_item_id: str
    linked_to: str | None
    flags: list[str]


class CardIds:
    """Append-only {event key: card id}. New keys get the next free n for their ticker and date."""

    def __init__(self, path: Path | None = None, mapping: dict[str, str] | None = None):
        self.path = path
        self.map: dict[str, str] = dict(mapping or {})
        if path and path.exists() and mapping is None:
            self.map = json.loads(path.read_text(encoding="utf-8"))

    def assign(self, events: list[ScoredEvent]) -> dict[str, str]:
        used: dict[str, int] = {}
        for cid in self.map.values():
            prefix, n = cid.rsplit("-", 1)
            used[prefix] = max(used.get(prefix, 0), int(n))
        for e in sorted(events, key=lambda e: (e.ticker, e.date, e.published_at.isoformat() if e.published_at else "~", e.key)):
            if e.key in self.map:
                continue
            prefix = f"QS-PSX-{e.ticker}-{e.date.strftime('%Y%m%d')}"
            used[prefix] = used.get(prefix, 0) + 1
            self.map[e.key] = f"{prefix}-{used[prefix]}"
        return self.map

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.map, indent=0, sort_keys=True), encoding="utf-8")


def build_card(e: ScoredEvent, card_id: str, as_of: date, cal: Calibration, half_lives: dict[str, float]) -> SignalCard:
    if e.date > as_of:
        raise ValueError(f"look-ahead: event {e.key} is dated {e.date}, after as_of {as_of}")
    if cal.as_of != as_of:
        raise ValueError(f"calibration is for {cal.as_of}, card is read for {as_of}")
    d = decay((as_of - e.date).days, half_lives.get(e.event_type, 5))
    exp, n, key, status = None, 0, None, "not applicable: market-level item (no stock-minus-index return)"
    if e.ticker != MACRO:
        em = expected_move(cal, e.event_type, bucket_of(e))
        key, status, n = em.basis, em.status, em.n_cases
        if em.by_horizon:
            exp = {f"{h}d": ExpectedMoveOut(mean_pct=s.mean_pct, median_pct=s.median_pct, ci90_low_pct=s.ci90_low_pct,
                                            ci90_high_pct=s.ci90_high_pct, n_cases=s.n)
                   for h, s in em.by_horizon.items() if s.mean_pct is not None}
    by_h = {h: reliability_of((exp or {}).get(h)) for h in ("1d", "2d", "5d")}
    sources = [s for s in e.sources if s.published is None or s.published <= as_of]
    return SignalCard(
        id=card_id, ticker=e.ticker, date=e.date, effective_day=e.effective_day, event_type=e.event_type, rule=e.rule,
        classified_by=e.classified_by, outcome=e.outcome, summary=e.summary, quote=e.quote, direction=e.direction, magnitude=e.magnitude,
        relevance=e.relevance, credibility=e.credibility, novelty=e.novelty, uncertainty=e.uncertainty, disagreement=e.disagreement,
        decay=round(d, 4), weight=round(e.weight * d, 4), scores=e.score_dict(), scorer_details=list(e.scores), expected_move_pct=exp,
        n_cases=n, calibration_key=key, calibration_status=status, calibration_as_of=cal.as_of, expected_move_note=EXPECTED_NOTE,
        reliability=by_h[RELIABILITY_HEADLINE], reliability_by_horizon=by_h,
        attribution=sorted({SOURCES[s.name].attribution for s in sources if s.name in SOURCES and SOURCES[s.name].attribution}),
        sources=sources, source_item_id=e.source_item_id,
        linked_to=e.linked_to, flags=list(e.flags) + (["llm_typed_uses_rule_typed_calibration"] if e.classified_by == "llm" else []))


def card_to_item(card: SignalCard) -> EvidenceItem:
    """The card as an EvidenceItem (kind "qual_score") for bundles: every number in `values` (D25), flat details, no null keys."""
    values: dict[str, float] = {k: float(getattr(card, k)) for k in
                                ("direction", "magnitude", "relevance", "credibility", "novelty", "uncertainty", "disagreement", "decay", "weight")}
    for name, v in card.scores.items():
        if v is not None:
            values[f"score_{name}"] = float(v)
    for h, m in (card.expected_move_pct or {}).items():
        values[f"expected_move_{h}_pct"] = m.mean_pct
        for part in ("ci90_low_pct", "ci90_high_pct"):
            if getattr(m, part) is not None:
                values[f"expected_move_{h}_{part}"] = getattr(m, part)
        values[f"n_cases_{h}"] = float(m.n_cases)
    details = {k: v for k, v in {"event_type": card.event_type, "rule": card.rule, "classified_by": card.classified_by,
                                 "outcome": card.outcome, "quote": card.quote, "summary": card.summary,
                                 "effective_day": card.effective_day.isoformat(), "calibration_key": card.calibration_key,
                                 "calibration_status": card.calibration_status, "calibration_as_of": card.calibration_as_of.isoformat(),
                                 "n_cases": card.n_cases, "source_item_id": card.source_item_id, "linked_to": card.linked_to,
                                 "flags": ";".join(card.flags) or None, "reliability": card.reliability,
                                 "reliability_1d": card.reliability_by_horizon["1d"], "reliability_2d": card.reliability_by_horizon["2d"],
                                 "reliability_5d": card.reliability_by_horizon["5d"],
                                 "attribution": "; ".join(card.attribution) or None}.items() if v is not None}
    exp = card.expected_move_pct or {}
    move = (f"expected 1-day move {exp['1d'].mean_pct:+.2f} % (90 % interval {exp['1d'].ci90_low_pct:+.2f} to {exp['1d'].ci90_high_pct:+.2f}, "
            f"n={exp['1d'].n_cases}, calibrated as of {card.calibration_as_of})" if "1d" in exp else f"no expected move ({card.calibration_status})")
    text = (f"Signal card {card.id} ({card.date.isoformat()}): {card.summary} Direction {card.direction:+.2f}, magnitude {card.magnitude}, "
            f"weight {card.weight:.2f}; {move}; reliability {card.reliability}"
            + ("; " + "; ".join(card.attribution) if card.attribution else "") + ".")
    return EvidenceItem(id=card.id, ticker=card.ticker, kind="qual_score", source="faithfultrader_scoring", date=card.date, text=text,
                        value=exp["1d"].mean_pct if "1d" in exp else None, values=values, sentiment=max(-1.0, min(1.0, card.direction)),
                        credibility=card.credibility, details=details,
                        sources=tuple(SourceRef(source=s.name, url=s.url, date=s.published) for s in card.sources) or None)


class TopCard(BaseModel):
    id: str
    event_type: str
    date: date
    weight: float
    direction: float
    magnitude: int
    summary: str


class DailySummary(BaseModel):
    ticker: str
    as_of: date
    qual_score: float                        # sum of direction x magnitude x weight over own cards (MACRO not included)
    cards_used: int
    attention_count: int                     # own qualitative items dated as_of
    attention_z: float | None                # against the ticker's own previous 60 trading days
    attention_flag: bool                     # z above 2
    attention_note: str
    disagreement: float | None               # weighted mean scorer disagreement of the cards used
    direction_spread: float | None           # spread (max - min) / 2 of card directions on as_of
    gdelt_tone_pakistan: dict | None         # newest MACRO GDELT tone item on or before as_of
    market_cards: int                        # MACRO cards in the lookback (reported apart, not in qual_score)
    market_score: float
    top_cards: list[TopCard]
    notes: list[str]


def attention(daily_counts: dict[date, int], trading_days: list[date], as_of: date, window: int = 60, min_days: int = 20) -> tuple[int, float | None, str]:
    """Items dated as_of against the previous `window` trading days (as_of itself excluded)."""
    today = daily_counts.get(as_of, 0)
    prior = [d for d in trading_days if d < as_of][-window:]
    if len(prior) < min_days:
        return today, None, f"only {len(prior)} earlier trading days in the data (need {min_days})"
    xs = [daily_counts.get(d, 0) for d in prior]
    mean = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (len(xs) - 1))
    if sd == 0:
        return today, None, f"no variation in the previous {len(prior)} trading days (mean {mean:.2f})"
    return today, round((today - mean) / sd, 4), f"against the previous {len(prior)} trading days (mean {mean:.2f}, sd {sd:.2f})"


def summary_to_item(s: DailySummary) -> EvidenceItem:
    """The daily summary as a citable EvidenceItem (kind "qual_score", id QSUM-PSX-<TICKER>-<YYYYMMDD>), dated as_of. Numbers in
    `values`; the top card ids in details, so an agent can cite the summary and the cards behind it."""
    values = {"qual_score": s.qual_score, "cards_used": float(s.cards_used), "attention_count": float(s.attention_count),
              "market_cards": float(s.market_cards), "market_score": s.market_score}
    for k in ("attention_z", "disagreement", "direction_spread"):
        if getattr(s, k) is not None:
            values[k] = float(getattr(s, k))
    tone = s.gdelt_tone_pakistan or {}
    if tone.get("tone") is not None:
        values["gdelt_tone_pakistan"] = float(tone["tone"])
    details = {"top_card_ids": ",".join(c.id for c in s.top_cards) or None, "attention_flag": s.attention_flag,
               "attention_note": s.attention_note, "gdelt_tone_item_id": tone.get("id"), "notes": " | ".join(s.notes)}
    z = f"{s.attention_z:+.2f}" if s.attention_z is not None else "n/a"
    text = (f"Qualitative summary for {s.ticker} after the close on {s.as_of.isoformat()}: score {s.qual_score:+.2f} from {s.cards_used} cards "
            f"(market-level cards apart: {s.market_cards}, score {s.market_score:+.2f}); attention {s.attention_count} items, z {z}; "
            f"top cards {', '.join(c.id for c in s.top_cards) or 'none'}.")
    return EvidenceItem(id=f"QSUM-PSX-{s.ticker}-{s.as_of.strftime('%Y%m%d')}", ticker=s.ticker, kind="qual_score", source="faithfultrader_scoring",
                        date=s.as_of, text=text, value=s.qual_score, values=values, details={k: v for k, v in details.items() if v is not None})
