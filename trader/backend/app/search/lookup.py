"""A data lookup: the dated facts the evidence store holds for one stock up to as_of (daily prices, announcements, results, news, the
market series), and, when a model backend is chosen, a short answer written from those facts with the evidence ids it rests on.

Rules kept here (CLAUDE.md): no look-ahead (nothing dated after as_of is read), ticker isolation (the stock's own items plus MACRO), every number
shown is dated and has a source (the price table is built by code, not by the model; a model sentence that cites an id the context does not hold
is marked unverified). What the model adds from its own knowledge is returned apart, labelled as not from our data.
"""

from __future__ import annotations

import time
from datetime import date

from pydantic import BaseModel, Field

from app.evidence.store import EvidenceStore
from app.llm.base import LLM, LLMError

QUAL_KINDS = ("announcement", "filing", "fundamental", "news", "qual_score")
DEFAULT_WINDOW = 10
MAX_WINDOW = 120
MAX_QUAL = 8

SYSTEM = """You answer DATA questions about one stock listed on the Pakistan Stock Exchange (PSX), from the numbered, dated items you are given.
- Answer the question directly in at most 120 words. Every number you state must come from an item, and you cite that item's id.
- Put each factual statement in `claims` with the ids it rests on. Never cite an id that is not in the list.
- If the items do not answer the question, say so and set `insufficient_data` to true.
- `general_knowledge`: optional, at most 3 short points from your own background knowledge (what the company does, what a term means). Never
  prices, dates or figures there, and nothing about events after the as-of date. They are shown labelled "model knowledge, not from our data".
- Do not give advice, predictions or a buy / sell / hold view: this is a data lookup. This is decision support, not financial advice."""


class LookupClaim(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    evidence_ids: list[str] = Field(default_factory=list, max_length=8)


class LookupAnswer(BaseModel):
    answer: str = Field(min_length=1, max_length=1200)
    claims: list[LookupClaim] = Field(default_factory=list, max_length=10)
    general_knowledge: list[str] = Field(default_factory=list, max_length=3)
    insufficient_data: bool = False


class PriceRow(BaseModel):
    id: str
    date: date
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    volume: float | None = None
    source: str


class ItemOut(BaseModel):
    id: str
    date: date
    kind: str
    source: str
    source_url: str | None = None
    text: str


class CheckedClaim(BaseModel):
    text: str
    evidence_ids: list[str]
    unverified_ids: list[str] = Field(default_factory=list)   # cited ids the context does not hold: the sentence is not backed by our data


class LookupResult(BaseModel):
    ticker: str
    company: str
    as_of: date
    window_days: int
    prices: list[PriceRow]                 # oldest first, built by code from the price items
    items: list[ItemOut]                   # announcements, results, news and market series shown to the model, newest first
    summary: str                           # built by code from the prices: always correct, always cites ids
    answer: str | None = None              # the model's answer; None when no model was used
    claims: list[CheckedClaim] = Field(default_factory=list)
    general_knowledge: list[str] = Field(default_factory=list)
    insufficient_data: bool = False
    provider: str = ""
    model: str = ""
    latency_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    model_error: str | None = None         # the model could not answer; the facts above still stand


def price_rows(store: EvidenceStore, ticker: str, as_of: date, window: int, around: list[date] | None = None) -> list[PriceRow]:
    prices = [i for i in store.index.for_ticker(ticker, as_of) if i.kind == "price"]
    keep = prices[-window:]
    for d in around or []:                 # dates written in the question: that day and the two trading days either side
        idx = [k for k, p in enumerate(prices) if p.date <= d]
        if idx:
            k = idx[-1]
            keep += prices[max(k - 2, 0):k + 3]
    seen, rows = set(), []
    for p in sorted(keep, key=lambda i: i.date):
        if p.id in seen:
            continue
        seen.add(p.id)
        v = p.values or {}
        rows.append(PriceRow(id=p.id, date=p.date, open=v.get("open"), high=v.get("high"), low=v.get("low"),
                             close=v.get("close", p.value), volume=v.get("volume"), source=p.source))
    return rows


def qual_items(store: EvidenceStore, ticker: str, as_of: date) -> list[ItemOut]:
    own = [i.visible_on(as_of) for i in store.index.for_ticker(ticker, as_of) if i.kind in QUAL_KINDS]
    own = sorted(own, key=lambda i: (i.date, i.id), reverse=True)[:MAX_QUAL]
    macro = store.macro_latest(as_of)
    return [ItemOut(id=i.id, date=i.date, kind=i.kind, source=i.source, source_url=i.source_url, text=i.text[:600]) for i in [*own, *macro]]


def summarise(ticker: str, rows: list[PriceRow]) -> str:
    closes = [r for r in rows if r.close is not None]
    if not closes:
        return f"No daily prices for {ticker} up to this date in the data."
    last = closes[-1]
    text = f"{ticker} closed at {last.close:,.2f} PKR on {last.date} [{last.id}]."
    if len(closes) > 1:
        first = closes[0]
        change = (last.close / first.close - 1) * 100 if first.close else 0.0
        hi = max(closes, key=lambda r: r.close)
        lo = min(closes, key=lambda r: r.close)
        text += (f" Over the {len(closes)} trading days from {first.date} [{first.id}] the close moved {change:+.2f}%;"
                 f" highest close {hi.close:,.2f} on {hi.date} [{hi.id}], lowest {lo.close:,.2f} on {lo.date} [{lo.id}].")
    return text


def prompt(question: str, ticker: str, company: str, as_of: date, rows: list[PriceRow], items: list[ItemOut]) -> str:
    lines = [f"QUESTION: {question}", f"STOCK: {ticker} ({company}). AS OF: {as_of}. Nothing after this date exists for you.", "", "DAILY PRICES (PKR):"]
    lines += [f"[{r.id}] {r.date} | open {r.open} high {r.high} low {r.low} close {r.close} volume {r.volume} | {r.source}" for r in rows]
    lines += ["", "OTHER ITEMS (newest first):"]
    lines += [f"[{i.id}] {i.date} | {i.kind} | {i.source} | {i.text}" for i in items] or ["(none)"]
    return "\n".join(lines)


def run_lookup(store: EvidenceStore, question: str, ticker: str, company: str, as_of: date, window: int, llm: LLM | None,
               around: list[date] | None = None, allow_model_knowledge: bool = True) -> LookupResult:
    window = max(1, min(window, MAX_WINDOW))
    rows = price_rows(store, ticker, as_of, window, around)
    items = qual_items(store, ticker, as_of)
    out = LookupResult(ticker=ticker, company=company, as_of=as_of, window_days=window, prices=rows, items=items, summary=summarise(ticker, rows))
    if llm is None:
        return out
    known = {r.id for r in rows} | {i.id for i in items}
    started = time.perf_counter()
    try:
        res = llm.complete_json_with_meta(SYSTEM, prompt(question, ticker, company, as_of, rows, items), LookupAnswer)
    except LLMError as exc:
        out.model_error = str(exc)
        out.provider, out.model = llm.provider, llm.model
        return out
    a = res.parsed
    out.answer = a.answer
    out.claims = [CheckedClaim(text=c.text, evidence_ids=[i for i in c.evidence_ids if i in known],
                               unverified_ids=[i for i in c.evidence_ids if i not in known]) for c in a.claims]
    out.general_knowledge = a.general_knowledge if allow_model_knowledge else []
    out.insufficient_data = a.insufficient_data
    out.provider, out.model = res.meta.provider, res.meta.model
    out.latency_ms = round((time.perf_counter() - started) * 1000, 1)
    out.prompt_tokens, out.completion_tokens = res.meta.prompt_tokens, res.meta.completion_tokens
    return out
