"""Scorer (b): a small finance lexicon for English headlines and PSX titles, written for this project (Prompt 4b).

The lists are short on purpose so a reader can check every word (docs/qual-quantization.md lists them). Phrases are matched before
single words, on lower-case word tokens; a sentiment word within two tokens after "not", "no", "never" or "without" counts the
other way. direction = (positive - negative) / (positive + negative); with no sentiment word the scorer ABSTAINS (None).
magnitude = number of sentiment hits, capped at 3. uncertainty = min(1, 0.3 x hedging hits). Litigation hits are counted (a flag).
PSX procedural phrases ("book closure", "closed period", "board meeting") are listed as deliberately NEUTRAL.

Loughran-McDonald (optional, OFF by default): set QUAL_LM_PATH to your own downloaded copy of
Loughran-McDonald_MasterDictionary_*.csv (sraf.nd.edu, read 2026-11-12: "free for use in academic research. For commercial licenses,
please contact us"). It is never copied into this repository. A category column holds the year a word was added; a negative year
means it was removed, so only positive years count.
"""

import csv
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

POSITIVE_PHRASES = ("interim dividend", "final dividend", "cash dividend", "bonus shares", "bonus issue", "record high", "all-time high",
                    "upper circuit", "profit up", "profits up", "earnings up", "higher profit", "net inflow", "rate cut", "cuts policy rate",
                    "new discovery", "gas discovery", "oil discovery")
NEGATIVE_PHRASES = ("lower circuit", "circuit breaker", "profit down", "profits down", "earnings down", "lower profit", "net outflow",
                    "rate hike", "raises policy rate", "sell-off", "trading halt", "loss per share", "circular debt")
NEUTRAL_PHRASES = ("book closure", "closed period", "close period", "board meeting", "general meeting", "corporate briefing")
POSITIVE = frozenset("""profit profits growth grow grows grew record surge surges surged rise rises rose gain gains gained jump jumps
jumped higher increase increased increases improve improved improves strong stronger beat beats boost boosts boosted rally rallies
rallied bullish upgrade upgraded expansion expands discovery award awarded win wins won recovery recover recovers rebound rebounds
surplus inflow inflows outperform outperforms robust upbeat optimism optimistic eases eased easing approval approved""".split())
NEGATIVE = frozenset("""loss losses decline declines declined fall falls fell drop drops dropped lower decrease decreased weak weaker
weakness miss misses missed cut cuts plunge plunges plunged slump slumps slumped bearish downgrade downgraded default defaults deficit
outflow outflows shortage crisis slowdown pressure pressures selloff halt halted suspended suspension shut shutdown strike penalty
fine fined ban banned curb curbs devaluation slide slides slid tumble tumbles tumbled worst concern concerns fears fear crash crashes
underperform pessimism losses""".split())
UNCERTAINTY = frozenset("""may might could uncertain uncertainty likely unlikely expected expects possible possibly reportedly
considering consider proposed propose plans plan mulls mull tentative volatility volatile unclear risk risks speculation speculative
rumour rumor rumours rumors sources unconfirmed if""".split())
LITIGATION = frozenset("""court courts lawsuit litigation petition tribunal appeal appeals verdict judgment judgement injunction
arbitration contempt prosecution""".split()) | frozenset({"show-cause", "stay"})
NEGATORS = frozenset({"not", "no", "never", "without"})

_TOKEN = re.compile(r"[a-z]+(?:-[a-z]+)*")


@dataclass(frozen=True)
class LexiconScore:
    scorer: str
    direction: float | None
    magnitude: int | None
    uncertainty: float
    positive: tuple[str, ...]
    negative: tuple[str, ...]
    hedges: tuple[str, ...]
    litigation: tuple[str, ...]

    @property
    def detail(self) -> str:
        return (f"positive {list(self.positive)}, negative {list(self.negative)}, hedging {list(self.hedges)}, "
                f"litigation {list(self.litigation)}")


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower().replace("’", "'"))


def score_text(text: str, positive=POSITIVE, negative=NEGATIVE, uncertainty=UNCERTAINTY, litigation=LITIGATION,
               pos_phrases=POSITIVE_PHRASES, neg_phrases=NEGATIVE_PHRASES, name: str = "lexicon") -> LexiconScore:
    low = " ".join(tokens(text))
    pos: list[str] = []
    neg: list[str] = []
    for ph in NEUTRAL_PHRASES:                     # neutral PSX phrases are removed first so their words count for nothing
        low = low.replace(ph, " ")
    for ph in pos_phrases:
        if ph in low:
            pos.append(ph)
            low = low.replace(ph, " ")
    for ph in neg_phrases:
        if ph in low:
            neg.append(ph)
            low = low.replace(ph, " ")
    toks = low.split()
    hedges, lit = [], []
    for i, t in enumerate(toks):
        flipped = any(w in NEGATORS for w in toks[max(0, i - 2):i])
        if t in positive:
            (neg if flipped else pos).append(t)
        elif t in negative:
            (pos if flipped else neg).append(t)
        if t in uncertainty:
            hedges.append(t)
        if t in litigation:
            lit.append(t)
    hits = len(pos) + len(neg)
    direction = (len(pos) - len(neg)) / hits if hits else None
    return LexiconScore(name, None if direction is None else round(direction, 4), min(3, hits) if hits else None,
                        min(1.0, 0.3 * len(hedges)), tuple(pos), tuple(neg), tuple(hedges), tuple(lit))


@dataclass(frozen=True)
class LMLists:
    positive: frozenset[str]
    negative: frozenset[str]
    uncertainty: frozenset[str]
    litigious: frozenset[str]


@lru_cache(maxsize=4)
def load_lm(path: str) -> LMLists:
    """Read a Loughran-McDonald master dictionary CSV (the user's own copy). Only positive years count (negative = removed)."""
    cats: dict[str, set[str]] = {"positive": set(), "negative": set(), "uncertainty": set(), "litigious": set()}
    with Path(path).open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            low = {k.strip().lower(): v for k, v in row.items() if k}
            word = str(low.get("word", "")).strip().lower()
            for c in cats:
                try:
                    if word and float(low.get(c) or 0) > 0:
                        cats[c].add(word)
                except ValueError:
                    continue
    if not any(cats.values()):
        raise ValueError(f"{path}: no Loughran-McDonald categories found (expected columns Word, Positive, Negative, Uncertainty, Litigious)")
    return LMLists(*(frozenset(cats[c]) for c in ("positive", "negative", "uncertainty", "litigious")))


def score_lm(text: str, lm: LMLists) -> LexiconScore:
    return score_text(text, lm.positive, lm.negative, lm.uncertainty, lm.litigious, (), (), name="lm")
