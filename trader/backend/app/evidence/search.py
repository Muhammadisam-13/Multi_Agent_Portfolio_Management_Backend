# Copied from Multi_Agent_Portfolio_Management_Backend/mizan/retrieval/bm25.py (commit ac2b73f),
# adapted: our EvidenceItem / EvidenceBundle, a score map for a list of items (context selection needs scores for chosen items, not only a top-k),
# dates compared with `date.toordinal`. The lexical.py normaliser (snowballstemmer) is not copied: plain lower-cased words are used.
"""BM25 keyword search over the items of one EvidenceBundle.

Search runs on items that build_bundle() already filtered by ticker and as_of, so it can never return future or other-ticker evidence.
"""

import re
from typing import Callable, Sequence

from rank_bm25 import BM25Okapi

from app.schemas import EvidenceItem

TOKEN_RE = re.compile(r"[a-z0-9]+")
STOPWORDS = frozenset("a an and are as at be by for from has in is it its of on or that the this to was were will with".split())


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]


def item_text(item: EvidenceItem) -> str:
    """What a question is matched against: the item's text and, when it has one, its own title."""
    title = (item.details or {}).get("title")
    return f"{item.text} {title}" if isinstance(title, str) else item.text


def scores(items: Sequence[EvidenceItem], query: str, tokenizer: Callable[[str], list[str]] = tokenize) -> dict[str, float]:
    """{item id: BM25 score} for the items sharing at least one term with the query (score > 0). Deterministic."""
    query_tokens = tokenizer(query)
    if not items or not query_tokens:
        return {}
    bm25 = BM25Okapi([tokenizer(item_text(it)) for it in items])
    raw = bm25.get_scores(query_tokens)
    return {it.id: float(s) for it, s in zip(items, raw) if s > 0}


def search(items: Sequence[EvidenceItem], query: str, k: int = 5,
           tokenizer: Callable[[str], list[str]] = tokenize) -> list[tuple[EvidenceItem, float]]:
    """Up to k (item, score) pairs, best first. Items sharing no term with the query are left out. Ties: newer date first, then id."""
    sc = scores(items, query, tokenizer)
    ranked = sorted((it for it in items if it.id in sc), key=lambda it: (-sc[it.id], -it.date.toordinal(), it.id))
    return [(it, sc[it.id]) for it in ranked[:k]]
