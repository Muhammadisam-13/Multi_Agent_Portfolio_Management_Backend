"""Which way a free-text question goes: `lookup` (data retrieval: prices, volumes, announcements, dates) or `analysis` (a decision or a forecast,
which needs the debate and the faithfulness layer). Rules only, no model call: it is instant, free, the same every time, and its reason can be shown.

The rule: a question that asks for a decision, a forecast, an explanation or advice about the user's own holdings is analysis, whatever else it
contains. Otherwise it is a lookup. A question with no recognisable stock and no data words is analysis too (open-ended, it needs reasoning).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from app.data.tickers import Universe, load_universe

_ANALYSIS = [
    (r"\bshould (i|we|you)\b", "asks what to do"),
    (r"\bwhat (should|do) (i|we)\b", "asks what to do"),
    (r"\b(buy|sell|hold|trim|exit|accumulate|invest|averag(e|ing) down)\b", "asks about buying, selling or holding"),
    (r"\b(worth|good (time|entry|bet|buy|investment)|undervalued|overvalued|cheap|expensive)\b", "asks for a judgement"),
    (r"\b(recommend|advice|advise|suggest|opinion|verdict)\b", "asks for a recommendation"),
    (r"\b(predict|forecast|outlook|expect|target|going to|likely|chance)\b", "asks about the future"),
    (r"\bwill (it|the|this|that|[a-z]{2,6}) .{0,30}\b(rise|fall|go up|go down|drop|gain|recover|move)\b", "asks about the future"),
    (r"\b(bullish|bearish|risk(y|s)?|safe)\b", "asks for a judgement"),
    (r"\bwhy (did|has|is|was)\b", "asks for an explanation"),
    (r"\b(my|our) (stocks?|portfolio|holdings?|shares|positions?)\b", "is about your own holdings"),
    (r"\b(analy[sz]e|analysis|compare|which is better)\b", "asks for an analysis"),
]
_LOOKUP = [
    r"\b(price|close[ds]?|closing|open(ed|ing)?|high|low|volume|traded|turnover)\b",
    r"\b(dividend|payout|bonus|announcement|notice|result|eps|earnings|board meeting|book closure)\b",
    r"\b(when|what was|how much|history|historical|last|previous|yesterday|today|ago|since|between|on \d)\b",
    r"\b(change|return|percent|%|52.?week)\b",
]
_ISO_DATE = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_LAST_N = re.compile(r"\b(?:last|past|previous)\s+(\d{1,3})\s+(trading\s+)?(day|days|session|sessions|week|weeks|month|months)\b", re.I)
_WORDS = {"week": 5, "weeks": 5, "month": 21, "months": 21, "day": 1, "days": 1, "session": 1, "sessions": 1}


@dataclass(frozen=True)
class RouteDecision:
    route: str                              # "lookup" or "analysis"
    reason: str                             # in words, for the user
    tickers: list[str] = field(default_factory=list)   # stocks named in the question, in order
    dates: list[date] = field(default_factory=list)    # ISO dates written in the question
    window_days: int | None = None          # "last 5 days", "past 2 weeks" in trading days


# Tickers that are also ordinary English words: only matched in capitals ("LUCK"), never as "luck" in a sentence.
_CAPITALS_ONLY = {"LUCK"}


def find_tickers(text: str, universe: Universe | None = None) -> list[str]:
    """Stocks named in the text: a ticker in any case (OGDC, ogdc; LUCK only in capitals, being a word), or a company name or alias in any case."""
    universe = universe or load_universe()
    found: list[tuple[int, str]] = []
    low = text.lower()
    for s in universe.stocks:
        flags = 0 if s.ticker in _CAPITALS_ONLY else re.IGNORECASE
        hits = [m.start() for m in re.finditer(rf"(?<![A-Za-z]){re.escape(s.ticker)}(?![A-Za-z])", text, flags)]
        for name in (*s.names, *s.aliases):
            i = low.find(name.lower())
            if i >= 0 and len(name) >= 4:
                hits.append(i)
        if hits:
            found.append((min(hits), s.ticker))
    return [t for _, t in sorted(found)]


def route_question(text: str, universe: Universe | None = None) -> RouteDecision:
    tickers = find_tickers(text, universe)
    dates = []
    for m in _ISO_DATE.finditer(text):
        try:
            dates.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            pass
    window = None
    m = _LAST_N.search(text)
    if m:
        window = min(int(m.group(1)) * _WORDS[m.group(3).lower()], 250)
    elif re.search(r"\blast week\b", text, re.I):
        window = 5
    elif re.search(r"\blast month\b", text, re.I):
        window = 21
    low = text.lower()
    reasons = []
    for pattern, why in _ANALYSIS:
        if re.search(pattern, low) and why not in reasons:
            reasons.append(why)
    common = dict(tickers=tickers, dates=dates, window_days=window)
    if reasons:
        return RouteDecision("analysis", "The question " + " and ".join(reasons[:2]) + ": that needs the debate and the faithfulness checks.", **common)
    if any(re.search(p, low) for p in _LOOKUP) or tickers:
        return RouteDecision("lookup", "The question asks for data (prices, dates, announcements): it is answered from the dated data, no debate needed.",
                             **common)
    return RouteDecision("analysis", "The question names no stock and no data to look up, so it needs reasoning: the debate handles it.", **common)
