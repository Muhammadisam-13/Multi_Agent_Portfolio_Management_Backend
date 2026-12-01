"""Context fields per event (Prompt 4b): timing, relevance, credibility, novelty, decay, and the combination of the scorers.
Every constant here is an assumption recorded in docs/decisions.md (D30)."""

import math
from datetime import date, datetime, time

from app.data.qual.dedupe import jaccard, title_tokens
from app.data.quant.calendar import TradingCalendar
from app.schemas import MACRO, PKT, EvidenceItem

SCORER_WEIGHTS = {"rules": 1.0, "llm": 0.8, "finbert": 0.6, "lexicon": 0.5, "lm": 0.5}
DEFAULT_MAGNITUDE = {"results": 2, "dividend_or_bonus": 2, "rights_issue": 2, "guidance_or_outlook": 2, "management_or_auditor_change": 1,
                     "board_meeting_notice": 1, "insider_dealing": 1, "legal_or_regulatory": 2, "merger_or_acquisition": 3,
                     "governance_problem": 2, "large_contract": 2, "macro_or_policy": 2, "sector_news": 1, "rumour_or_opinion": 1, "other": 1}
MACRO_DEFAULT_RELEVANCE = 0.5          # market-level item with no LLM relevance
REPEAT_JACCARD, REPEAT_DAYS = 0.8, 10  # same type, title overlap >= 0.8 within 10 days: a repeat, counts once (novelty 0)
NEAR_JACCARD, NEAR_DAYS = 0.5, 5       # overlap >= 0.5 within 5 days: partly new (novelty 0.5)


def parse_cutoff(text: str) -> time:
    h, m = text.split(":")
    return time(int(h), int(m))


def effective_day(item: EvidenceItem, calendar: TradingCalendar, cutoff: time) -> date:
    """The first PSX close at which the item could certainly have been traded on.
    Published before `cutoff` (Pakistan time) on a day the calendar knows as a trading day: that day's close. Otherwise (after the
    cutoff, on a closed day, or with no known time): the next trading day's close (the conservative rule of the prompt)."""
    d = item.date
    days = set(calendar.days)
    if item.published_at is not None and d in days:
        local = item.published_at.astimezone(PKT)
        if local.date() == d and local.time() < cutoff:
            return d
    return calendar.next_trading_day_after(d)


def credibility(item: EvidenceItem, table: dict[str, float]) -> float:
    if item.source in table:
        return float(table[item.source])
    return float(item.credibility if item.credibility is not None else table.get("social", 0.2))


def alias_relevance(item: EvidenceItem) -> float | None:
    """Own PSX items: 1.0. News linked by the ticker in capitals: 0.9, by a name or alias: 0.8. MACRO: None (the LLM decides)."""
    if item.ticker == MACRO:
        return None
    if item.source.startswith("psx_"):
        return 1.0
    if item.matched_alias:
        return 0.9 if item.matched_alias == item.ticker else 0.8
    return 0.6


def relevance(item: EvidenceItem, llm_relevance: float | None) -> float:
    a = alias_relevance(item)
    if a is None:
        return llm_relevance if llm_relevance is not None else MACRO_DEFAULT_RELEVANCE
    if a == 1.0 or llm_relevance is None:
        return a
    return round((a + llm_relevance) / 2, 4)


def decay(age_days: float, half_life_days: float) -> float:
    return 1.0 if age_days <= 0 else math.exp(-math.log(2) * age_days / max(half_life_days, 1e-9))


def combine(scores: list[tuple[str, float | None, int | None]], event_type: str) -> tuple[float, int, float, list[str]]:
    """(scorer, direction, magnitude) -> (direction, magnitude, disagreement, flags). Abstentions (None) are left out.
    direction = weighted mean (SCORER_WEIGHTS); disagreement = (max - min) / 2 of the answering directions (0 with fewer than two);
    magnitude = the first answering scorer in the order rules, llm, finbert, lexicon, lm, else the event type's default."""
    answered = [(s, d) for s, d, _ in scores if d is not None]
    flags = []
    if answered:
        w = sum(SCORER_WEIGHTS.get(s, 0.5) for s, _ in answered)
        direction = sum(SCORER_WEIGHTS.get(s, 0.5) * d for s, d in answered) / w
    else:
        direction = 0.0
        flags.append("no_scorer_gave_a_direction")
    ds = [d for _, d in answered]
    disagreement = (max(ds) - min(ds)) / 2 if len(ds) >= 2 else 0.0
    if disagreement >= 0.5:
        flags.append("scorers_disagree")
    order = ["rules", "llm", "finbert", "lexicon", "lm"]
    mags = sorted(((order.index(s) if s in order else 9, m) for s, _, m in scores if m is not None))
    magnitude = mags[0][1] if mags else DEFAULT_MAGNITUDE.get(event_type, 1)
    return round(max(-1.0, min(1.0, direction)), 4), int(magnitude), round(disagreement, 4), flags


def novelty_for(title: str, event_type: str, day: date, earlier: list[tuple[str, str, date, str]]) -> tuple[float, str | None]:
    """earlier: (title, event type, date, key) of the same ticker's events before this one. Returns (novelty, key it repeats)."""
    toks = title_tokens(title)
    best: tuple[float, str | None] = (1.0, None)
    if len(toks) < 3:                      # too short to tell a repeat from a new event with a generic title
        return best
    for t, et, d, key in earlier:
        if et != event_type:
            continue
        gap = (day - d).days
        if gap < 0:
            continue
        j = jaccard(toks, title_tokens(t)) if toks else (1.0 if t == title else 0.0)
        if j >= REPEAT_JACCARD and gap <= REPEAT_DAYS:
            return 0.0, key
        if j >= NEAR_JACCARD and gap <= NEAR_DAYS and best[0] > 0.5:
            best = (0.5, key)
    return best


def as_utc_day(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text)).date()
    except ValueError:
        return None
