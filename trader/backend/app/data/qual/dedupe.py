"""De-duplication of qualitative items (D29): one event item that lists every source and link.

Titles are normalised (lower case, punctuation and a few stop words removed, a trailing " - Source" dropped). Two items are
the same event when they belong to the same ticker, are dated within `window_days` of each other and the token overlap
(Jaccard) of their titles is at least `threshold`. News uses a loose threshold (the same story is worded differently by
different papers); announcements use 1.0, i.e. the same normalised title, which is what a repeated posting looks like.

The kept item is the earliest one (date, then publication time, then id). It gets `sources` (all reports, the kept one first)
and `details["reports"]`, the number of reports. Dropped ids are returned so the manifest can say what was merged. Nothing is
dropped silently, and nothing is merged across tickers (ticker isolation) or across kinds.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.schemas import EvidenceItem, SourceRef

STOP = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "at", "by", "as", "is", "are", "with", "from", "its", "it"}
_SUFFIX = re.compile(r"\s+[-|–—]\s+[^-|–—]{2,40}$")
_WORD = re.compile(r"[a-z0-9]+")
_MAX = datetime.max.replace(tzinfo=timezone.utc)


def title_of(item: EvidenceItem) -> str:
    return str((item.details or {}).get("title") or item.text)


def title_tokens(title: str) -> frozenset[str]:
    t = _SUFFIX.sub("", title.strip())
    return frozenset(w for w in _WORD.findall(t.lower().replace("&", " and ")) if w not in STOP)


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass
class DedupeReport:
    clusters: int = 0                                   # events with more than one report
    dropped: dict[str, str] = field(default_factory=dict)   # dropped id -> id of the item that was kept

    @property
    def merged(self) -> int:
        return len(self.dropped)


def _order(i: EvidenceItem):
    return (i.date, i.published_at or _MAX, i.id)


def dedupe(items: list[EvidenceItem], threshold: float = 0.6, window_days: int = 3, min_tokens: int = 3
           ) -> tuple[list[EvidenceItem], DedupeReport]:
    report = DedupeReport()
    kept: list[tuple[EvidenceItem, frozenset[str], list[EvidenceItem]]] = []     # (first item, its tokens, all members)
    for it in sorted(items, key=_order):
        toks = title_tokens(title_of(it))
        home = None
        for first, ftoks, members in kept:
            if first.ticker != it.ticker or first.kind != it.kind:
                continue
            if abs((it.date - members[-1].date).days) > window_days:
                continue
            if len(toks) >= min_tokens and len(ftoks) >= min_tokens and jaccard(toks, ftoks) >= threshold:
                home = members
                break
            if threshold >= 1.0 and toks == ftoks and toks:          # identical short titles still count as repeats
                home = members
                break
        if home is None:
            kept.append((it, toks, [it]))
        else:
            home.append(it)
    out: list[EvidenceItem] = []
    for first, _, members in kept:
        refs = tuple(SourceRef(source=m.source, url=m.source_url, title=title_of(m), date=m.date) for m in members)
        details = {**(first.details or {}), "reports": len(members)}
        if len(members) > 1:
            report.clusters += 1
            for m in members[1:]:
                report.dropped[m.id] = first.id
            details["merged_ids"] = ",".join(m.id for m in members[1:])
        out.append(first.model_copy(update={"sources": refs, "details": details}))
    return out, report
