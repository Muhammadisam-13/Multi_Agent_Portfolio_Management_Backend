"""Link a news headline to tickers by company name, ticker and a small hand-written alias list (D29).

The rule is deliberately simple so it can be audited, and every match is recorded on the item (`matched_alias`):
  1. A ticker matches only as a whole word written in capitals ("LUCK" matches, "best of luck" does not).
  2. A company name or alias matches as a whole phrase, ignoring case, punctuation, "&" versus "and", and the words
     "limited", "ltd", "company", "co", "the" at the ends of a name ("Oil & Gas Development Company Limited" and
     "Oil and Gas Development" are the same phrase).
  3. Nothing else: no fuzzy matching, no sector words, no guessing from context.
An item that names no company is market-wide (ticker MACRO). An item that names more than `max_tickers` companies is a
market wrap and is also MACRO: it is not about any one of them.
"""

import re
from dataclasses import dataclass

from app.data.tickers import Universe
from app.schemas import MACRO

_NOISE = {"limited", "ltd", "company", "co", "the", "pvt", "private"}
_WORD = re.compile(r"[a-z0-9]+")


def normalise(text: str) -> list[str]:
    """Lower-case word tokens, '&' read as 'and', punctuation dropped."""
    return _WORD.findall(text.lower().replace("&", " and "))


def _phrase(text: str) -> tuple[str, ...]:
    """Token phrase of a company name or alias, with "limited", "the" ... dropped from its ends, but only while at least two words
    remain: "Systems Limited" must not become the bare word "systems", which would match "payment systems"."""
    toks = normalise(text)
    while len(toks) > 2 and toks[-1] in _NOISE:
        toks.pop()
    while len(toks) > 2 and toks[0] in _NOISE:
        toks.pop(0)
    return tuple(toks)


@dataclass(frozen=True)
class AliasMatch:
    ticker: str
    alias: str          # what matched, as written in the universe file (or the ticker itself)


class AliasMatcher:
    def __init__(self, universe: Universe, max_tickers: int = 3):
        self.max_tickers = max_tickers
        self._phrases: list[tuple[tuple[str, ...], str, str]] = []      # (token phrase, ticker, alias as written)
        self._tickers = {s.ticker for s in universe.stocks if len(s.ticker) >= 3}
        for s in universe.stocks:
            for alias in dict.fromkeys([*s.names, *s.aliases]):
                ph = _phrase(alias)
                if ph:
                    self._phrases.append((ph, s.ticker, alias))
        self._phrases.sort(key=lambda p: -len(p[0]))                    # the longest phrase wins when two overlap

    def match(self, text: str) -> list[AliasMatch]:
        """Every ticker named in the text, in order of first appearance of its first match; one match per ticker."""
        found: dict[str, tuple[int, str]] = {}
        toks = normalise(text)
        for ph, ticker, alias in self._phrases:
            n = len(ph)
            for i in range(len(toks) - n + 1):
                if tuple(toks[i:i + n]) == ph:
                    if ticker not in found or i < found[ticker][0]:
                        found[ticker] = (i, alias)
                    break
        for m in re.finditer(r"(?<![A-Za-z0-9])([A-Z]{3,6})(?![A-Za-z0-9])", text):
            if m.group(1) in self._tickers and m.group(1) not in found:
                found[m.group(1)] = (len(text) + m.start(), m.group(1))
        return [AliasMatch(t, a) for t, (_, a) in sorted(found.items(), key=lambda kv: kv[1][0])]

    def tickers_for(self, text: str) -> list[AliasMatch]:
        """The matches to use for an item: none (-> MACRO) when nothing matched or too many companies are named."""
        found = self.match(text)
        return found if 0 < len(found) <= self.max_tickers else []


def market_ticker() -> str:
    return MACRO
