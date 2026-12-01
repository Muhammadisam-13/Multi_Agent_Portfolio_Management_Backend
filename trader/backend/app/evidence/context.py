# Adapted from Multi_Agent_Portfolio_Management_Backend/mizan/retrieval/context.py (commit ac2b73f): the same idea (cut a bundle to a token budget,
# deterministically, using only the bundle it is given) with different priorities (indicator summary, market context, supported cards, then the rest),
# the cost taken from the RENDERED line instead of `item.text`, and a dropped-items report. The token estimate follows retrieval/sizing.py
# (characters / chars_per_token, 3 = pessimistic); sizing.py itself is not copied (its CLI reports whole-bundle sizes, which select_context now reports).
"""Choose the items of a bundle that go into a model's prompt, and render them as one compact text block (Prompt 5).

Priority (D33), highest first; inside a group the order is deterministic:
  0  the latest indicator summary, then the base rates (D34; with `horizon_days` only that horizon's; the other horizons are dropped)
  1  the compact price context
  2  market context: KSE-100 first, then the sector index, then the other macro series by id, then the newest GDELT tone
  3  the daily qualitative summary
  4  cards whose reliability is "supported", by weight (highest first), then newest, then id
  5  everything else (announcements, filings, news, market news, weak and no_history cards): when a question is given, by BM25 relevance to it first;
     then by weight (a card's weight, else the source credibility), newest first, then id

An item that does not fit the remaining budget is dropped and the next ones are tried, so a small low-priority item can still fill a gap; every dropped
item is reported with its reason. Nothing outside the bundle can enter, so the cut cannot add look-ahead or another ticker's items.
"""

import math
import re
from dataclasses import dataclass
from datetime import date

from app.data.quant.baserate import horizon_of, is_baserate
from app.evidence import search
from app.evidence.attribution import attribution_for
from app.schemas import MACRO, EvidenceBundle, EvidenceItem

PRICE_CONTEXT = re.compile(r"-PXCTX-")
NO_FIELDS_KINDS = {"indicator"}                    # their text already spells every number
CARD_PREFIX = "QS-"
SUMMARY_PREFIX = "QSUM-"
GROUP_NAMES = {0: "indicator summary", 1: "price context", 2: "market context", 3: "qualitative summary", 4: "supported cards", 5: "other evidence"}


def _num(v: float) -> str:
    if abs(v) >= 1e6:
        return f"{v:.0f}"
    return f"{round(v, 4):g}"


def _flat(text: str) -> str:
    return " ".join(text.split())


MACRO_ID = re.compile(r"^MACRO-[A-Z0-9_]+-(\d{4}-\d{2}-\d{2})$")


def render_line(item: EvidenceItem, as_of: date | None = None) -> str:
    """`[id] date | kind | source | text`, one line. The text is followed by the item's named numbers (`values`) unless the text already spells them,
    by the card's reliability label, by the age of a macro value at `as_of` (its text gives the age at the date it became visible, not at as_of),
    and by the source attribution Dawn's permission asks for."""
    text = _flat(item.text)
    m = MACRO_ID.match(item.id) if as_of is not None and item.kind == "macro" else None
    if m and (as_of - date.fromisoformat(m.group(1))).days > 0:
        text += f" [age at as_of {as_of.isoformat()}: {(as_of - date.fromisoformat(m.group(1))).days} days]"
    reliability = (item.details or {}).get("reliability")
    if item.kind == "qual_score" and reliability and f"reliability {reliability}" not in text:
        text += f" [reliability: {reliability}]"
    for line in attribution_for(item):
        if line not in text:
            text += f" [{line}]"
    if item.values and item.kind not in NO_FIELDS_KINDS and not item.id.startswith(CARD_PREFIX):
        text += " | fields: " + ", ".join(f"{k}={_num(v)}" for k, v in sorted(item.values.items()))
    return f"[{item.id}] {item.date.isoformat()} | {item.kind} | {item.source} | {text}"


def render_context(items, as_of: date | None = None) -> str:
    """The compact numbered text block for the LLM: one `render_line` per item, in the order given."""
    return "\n".join(render_line(i, as_of) for i in items)


def line_cost(line: str, chars_per_token: float = 3.0) -> int:
    """Estimated tokens of one rendered line (its characters / chars_per_token, rounded up, plus one for the newline)."""
    return math.ceil(len(line) / chars_per_token) + 1


def _key(item: EvidenceItem) -> str:
    return item.id.split("-")[1] if item.ticker == MACRO and item.kind == "macro" else ""


def group_label(item: EvidenceItem) -> str:
    """The name of the item's group for display ("base rate" is its own label inside group 0)."""
    return "base rate" if is_baserate(item) else GROUP_NAMES[group_of(item)]


def group_of(item: EvidenceItem) -> int:
    if item.kind == "indicator":
        return 0
    if PRICE_CONTEXT.search(item.id):
        return 1
    if item.ticker == MACRO and item.kind in ("macro", "tone"):
        return 2
    if item.id.startswith(SUMMARY_PREFIX):
        return 3
    if item.id.startswith(CARD_PREFIX) and (item.details or {}).get("reliability") == "supported":
        return 4
    return 5


def weight_of(item: EvidenceItem) -> float:
    if item.values and "weight" in item.values:
        return item.values["weight"]
    return item.credibility if item.credibility is not None else 0.5


@dataclass(frozen=True)
class Dropped:
    id: str
    kind: str
    group: int
    tokens: int
    reason: str


@dataclass(frozen=True)
class Selected:
    item: EvidenceItem
    group: int
    line: str
    tokens: int
    relevance: float | None = None          # BM25 score against the question, when one was given


@dataclass(frozen=True)
class ContextSelection:
    selected: tuple[Selected, ...]          # in priority order
    budget_tokens: int
    used_tokens: int
    dropped: tuple[Dropped, ...]
    question: str | None
    chars_per_token: float

    @property
    def items(self) -> tuple[EvidenceItem, ...]:
        return tuple(s.item for s in self.selected)

    @property
    def text(self) -> str:
        return "\n".join(s.line for s in self.selected)

    def dropped_by_kind(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for d in self.dropped:
            out[d.kind] = out.get(d.kind, 0) + 1
        return dict(sorted(out.items()))


def _order(bundle_items, question: str | None, tokenizer=None) -> tuple[list[tuple[int, EvidenceItem]], dict[str, float]]:
    qual = [i for i in bundle_items if group_of(i) == 5]
    if not question:
        scores = {}
    elif tokenizer is None:
        scores = search.scores(qual, question)
    else:                                                                       # e.g. Mizan's normalised tokenizer (app/bridge/mizan.py, D39)
        scores = search.scores(qual, question, tokenizer=tokenizer)

    def key(item: EvidenceItem):
        g = group_of(item)
        if g == 2:
            # KSE-100, then the sector index, then the rest by id, then the tone series last
            rank = 0 if _key(item) == "KSE100" else (1 if _key(item) in ("OGTI", "BKTI") else (3 if item.kind == "tone" else 2))
            return (g, rank, item.id)
        if g == 0:
            return (g, 1 if is_baserate(item) else 0, item.id)                  # the indicator first, then the base rates (H1, H2, H5 by id order)
        if g in (1, 3):
            return (g, 0, item.id)
        if g == 4:
            return (g, -weight_of(item), -item.date.toordinal(), item.id)
        return (g, -scores.get(item.id, 0.0), -weight_of(item), -item.date.toordinal(), item.id)

    return [(group_of(i), i) for i in sorted(bundle_items, key=key)], scores


def select_context(bundle: EvidenceBundle, budget_tokens: int = 3500, question: str | None = None,
                   chars_per_token: float = 3.0, horizon_days: int | None = None, tokenizer=None) -> ContextSelection:
    """Items of `bundle` under `budget_tokens`, in priority order (module docstring); used tokens and every dropped item are reported.

    With `horizon_days`, the base rates of the other horizons are left out (and reported as dropped): a debate about 2 days must not
    take its range from the 5-day distribution. `tokenizer` (default: plain words) ranks the qualitative items against the question."""
    if budget_tokens < 0:
        raise ValueError("budget_tokens must not be negative")
    ordered, scores = _order(bundle.items, question.strip() if question else None, tokenizer)
    chosen: list[Selected] = []
    dropped: list[Dropped] = []
    used = 0
    for group, item in ordered:
        line = render_line(item, bundle.as_of)
        cost = line_cost(line, chars_per_token)
        if horizon_days is not None and is_baserate(item) and horizon_of(item) != horizon_days:
            dropped.append(Dropped(item.id, item.kind, group, cost, f"base rate of another horizon (the question is about {horizon_days} days)"))
            continue
        if used + cost <= budget_tokens:
            chosen.append(Selected(item, group, line, cost, scores.get(item.id) if question else None))
            used += cost
        else:
            dropped.append(Dropped(item.id, item.kind, group, cost, f"over budget ({used} of {budget_tokens} tokens used, this line needs {cost})"))
    return ContextSelection(tuple(chosen), budget_tokens, used, tuple(dropped), question, chars_per_token)
