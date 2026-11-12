"""Score qualitative items into ScoredEvents (Prompt 4b): classify, three scorers, combine, context fields, novelty.

Inputs are EvidenceItems of kind announcement, filing or news (tone items are not events: the daily summary shows GDELT tone as is).
Scorers see only an item's stored text (`scored_text`) and, for numbers, the ticker's EARLIER filings and the last close before the
item: nothing dated after the item is used, so a stored event never depends on a later date. The LLM rubric is asked only for
news headlines and unclassified announcements dated within QUAL_LLM_RECENT_DAYS of the build end (history is typed by rules only:
the backfill is too large for the free budget, and a model judging 2016-2025 items may know what happened next).
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from app.core.config import Settings
from app.data.qual.registry import SOURCES
from app.data.qual.scoring import context as ctx
from app.data.qual.scoring.events import classify, title_of
from app.data.qual.scoring.finbert import finbert_scorer
from app.data.qual.scoring.lexicon import load_lm, score_lm, score_text
from app.data.qual.scoring.llm_rubric import LLMBudget, RubricInput, RubricRun, score_items as rubric_score
from app.data.qual.scoring.models import ScoredEvent, ScorerScore, SourceOut
from app.data.qual.scoring.numbers import NumberScore, has_payout, score_payout, score_results
from app.data.quant.calendar import TradingCalendar
from app.data.tickers import Universe
from app.llm.base import LLM
from app.schemas import MACRO, EvidenceItem

SCORED_KINDS = ("announcement", "filing", "news")
LABEL = {"results": "financial results", "dividend_or_bonus": "dividend or bonus", "rights_issue": "rights issue",
         "guidance_or_outlook": "guidance or outlook", "management_or_auditor_change": "management or auditor change",
         "board_meeting_notice": "board meeting notice", "insider_dealing": "director or insider share dealing",
         "legal_or_regulatory": "legal or regulatory action", "merger_or_acquisition": "merger or acquisition",
         "governance_problem": "governance problem", "large_contract": "large contract or discovery", "macro_or_policy": "macro or policy",
         "sector_news": "sector news", "rumour_or_opinion": "rumour or opinion", "other": "other"}
_MAX = datetime.max.replace(tzinfo=timezone.utc)


@dataclass
class ScoreRun:
    events: list[ScoredEvent] = field(default_factory=list)
    llm: RubricRun = field(default_factory=RubricRun)
    budget: LLMBudget | None = None
    llm_requested: int = 0
    skipped: dict[str, int] = field(default_factory=dict)


def scored_text(item: EvidenceItem) -> str:
    """What the scorers see: the PSX title, or the headline plus the stored snippet (never more than 4a stored)."""
    if item.kind == "news":
        return item.text.split("): ", 1)[1] if "): " in item.text else title_of(item)
    return title_of(item)


def _word(d: float) -> str:
    return ("clearly positive" if d >= 0.6 else "mildly positive" if d > 0.1 else "clearly negative" if d <= -0.6
            else "mildly negative" if d < -0.1 else "neutral")


def _quote(item: EvidenceItem, text: str) -> str | None:
    src = SOURCES.get(item.source)
    n = src.quote_chars if src else 0
    if n <= 0 or not text:
        return None
    if len(text) <= n:
        return text
    cut = text[:n - 1].rsplit(" ", 1)[0]
    return (cut or text[:n - 1]) + "…"


def _sources(item: EvidenceItem) -> tuple[SourceOut, ...]:
    fetched = ctx.as_utc_day(str((item.details or {}).get("fetched_utc") or "")) if item.details else None
    refs = item.sources or ()
    if not refs:
        return (SourceOut(name=item.source, url=item.source_url, published=item.date, fetched=fetched),)
    return tuple(SourceOut(name=r.source, url=r.url, published=r.date, fetched=fetched if n == 0 else None) for n, r in enumerate(refs))


def _summary(item: EvidenceItem, event_type: str, direction: float, ns: NumberScore | None) -> str:
    who = "Market-level" if item.ticker == MACRO else item.ticker
    if event_type == "results" and item.kind == "filing":
        title = str((item.details or {}).get("title", "financial results"))
        return f"{item.ticker} {title[0].lower() + title[1:]}: {ns.detail if ns else 'no numbers'}."
    if event_type == "dividend_or_bonus" and item.kind == "filing":
        return f"{item.ticker} payout with its results: {ns.detail if ns else 'no payout figure'}."
    if item.kind == "news":
        return f"{who} news headline ({item.source}, {item.date.isoformat()}) about {LABEL[event_type]}; scored {_word(direction)}."
    return f"{item.ticker} PSX announcement of {item.date.isoformat()} typed as {LABEL[event_type]}; scored {_word(direction)}."


def _llm_inputs(items: list[EvidenceItem], classes: dict, universe: Universe, build_end: date,
                recent_days: int) -> tuple[list[RubricInput], set[str]]:
    """(every item the rubric may score: news and unclassified announcements of any date; the keys recent enough to be SENT)."""
    out, recent = [], set()
    for i in items:
        if i.kind != "news" and classes[i.id].event_type is not None:
            continue
        info = universe.get(i.ticker) if i.ticker != MACRO else None
        out.append(RubricInput(i.id, i.ticker, info.company_name if info else "the Pakistani stock market", scored_text(i)))
        if (build_end - i.date).days <= recent_days:
            recent.add(i.id)
    return out, recent


def score_evidence(items: list[EvidenceItem], settings: Settings, calendar: TradingCalendar, universe: Universe,
                   closes: dict[str, pd.Series] | None = None, breaks: dict[str, list[date]] | None = None, llm: LLM | None = None,
                   cache_dir: Path | None = None, build_end: date | None = None) -> ScoreRun:
    closes, breaks = closes or {}, breaks or {}
    cache_dir = Path(cache_dir or settings.data_dir / "cache" / "qual_scores" / "llm")
    cands = sorted((i for i in items if i.kind in SCORED_KINDS), key=lambda i: (i.date, i.published_at or _MAX, i.id))
    run = ScoreRun(skipped=dict(Counter(i.kind for i in items if i.kind not in SCORED_KINDS)))
    build_end = build_end or max((i.date for i in cands), default=date.today())
    classes = {i.id: classify(i) for i in cands}
    lm = load_lm(settings.qual_lm_path) if settings.qual_lm_path else None
    finbert = finbert_scorer(settings)                         # None unless switched on (raises if on and not installed)

    inputs, recent = _llm_inputs(cands, classes, universe, build_end, settings.qual_llm_recent_days)
    run.llm_requested = len(recent)
    run.budget = LLMBudget(settings.qual_llm_max_calls, settings.qual_llm_max_tokens)
    # cached answers are read for every eligible item (also without --llm), so a later build gives an item the answer it got before;
    # the recent-days window limits only what may be SENT
    run.llm = rubric_score(llm, inputs, run.budget, cache_dir, settings.qual_llm_batch_size, settings.qual_llm_max_output_tokens,
                           model=settings.llm_model.strip() or None, allow_new=recent)
    cutoff = ctx.parse_cutoff(settings.qual_close_cutoff_pkt)

    filings_by_ticker: dict[str, list[EvidenceItem]] = defaultdict(list)
    payouts_by_ticker: dict[str, list[EvidenceItem]] = defaultdict(list)
    for i in cands:
        if i.kind == "filing":
            filings_by_ticker[i.ticker].append(i)
            if has_payout(i):
                payouts_by_ticker[i.ticker].append(i)

    for item in cands:
        cls = classes[item.id]
        text = scored_text(item)
        ans = run.llm.scores.get(item.id)
        lex = score_text(text)
        base_scores = [ScorerScore(scorer="lexicon", direction=lex.direction, magnitude=lex.magnitude, detail=lex.detail)]
        if lm is not None:
            s = score_lm(text, lm)
            base_scores.append(ScorerScore(scorer="lm", direction=s.direction, magnitude=s.magnitude, detail=s.detail))
        if finbert is not None:
            base_scores += finbert.score([text])
        if ans is not None:
            base_scores.append(ScorerScore(scorer="llm", direction=round(ans.direction, 4), magnitude=ans.magnitude,
                                           detail=f"{ans.reason} (event type {ans.event_type}, relevance {ans.relevance}, "
                                                  f"uncertainty {ans.uncertainty})"))
        flags = []
        if item.id in run.llm.rejected:
            flags.append("llm_not_scored")    # the reason (budget, history, ...) depends on the run: it goes to the manifest, not the event
        event_type = cls.event_type or (ans.event_type if ans else "other")
        classified_by = "rules" if cls.event_type else "llm" if ans else "default"
        rule = cls.rule if cls.event_type or not ans else "llm_rubric"
        earlier_f = [f for f in filings_by_ticker[item.ticker] if f.date < item.date]
        earlier_p = [f for f in payouts_by_ticker[item.ticker] if f.date < item.date]

        plans: list[tuple[str, NumberScore | None]] = [(event_type, None)]
        if item.kind == "filing":
            plans = [("results", score_results(item, earlier_f, breaks.get(item.ticker, [])))]
            if has_payout(item):
                plans.append(("dividend_or_bonus", score_payout(item, earlier_p, closes.get(item.ticker), breaks.get(item.ticker, []))))
        for et, ns in plans:
            scores = list(base_scores)
            if ns is not None:
                scores.insert(0, ScorerScore(scorer="rules", direction=ns.direction, magnitude=ns.magnitude, detail=ns.detail,
                                             numbers=ns.numbers))
            direction, magnitude, disagreement, cflags = ctx.combine([(s.scorer, s.direction, s.magnitude) for s in scores], et)
            unc = max(lex.uncertainty, ans.uncertainty if ans else 0.0)
            run.events.append(ScoredEvent(
                key=f"{item.id}|{et}", source_item_id=item.id, ticker=item.ticker, date=item.date, published_at=item.published_at,
                effective_day=ctx.effective_day(item, calendar, cutoff), kind=item.kind, source=item.source, event_type=et,
                rule=cls.rule if item.kind == "filing" else rule, classified_by="rules" if item.kind == "filing" else classified_by,
                outcome=ns.outcome if ns else None, title=title_of(item), scored_text=text, summary=_summary(item, et, direction, ns),
                quote=_quote(item, text), direction=direction, magnitude=magnitude,
                relevance=ctx.relevance(item, ans.relevance if ans else None), credibility=ctx.credibility(item, settings.qual_credibility),
                novelty=1.0, uncertainty=round(min(1.0, unc), 4), disagreement=disagreement, scores=tuple(scores),
                flags=tuple(flags + cflags + list(ns.flags if ns else ())), sources=_sources(item)))
    run.events = apply_novelty(run.events)
    return run


def apply_novelty(events: list[ScoredEvent]) -> list[ScoredEvent]:
    """Repeats count once. (1) Results: a ticker's results events within one day of each other (the table row, its consolidated twin,
    PSX's 'Financial Results' announcement) are ONE event: the standalone filing is the primary (novelty 1, effective day = the
    earliest of the group), the others novelty 0 and linked to it. (2) News: a headline that repeats an earlier one of the same
    ticker and type (title overlap, see context.novelty_for) gets novelty 0 or 0.5. PSX announcements are otherwise novel: each has
    its own document, and identical generic titles ("Material Information") are different notices."""
    out = {e.key: e for e in events}
    by_ticker: dict[str, list[ScoredEvent]] = defaultdict(list)
    for e in events:
        by_ticker[e.ticker].append(e)
    for evs in by_ticker.values():
        res = sorted((e for e in evs if e.event_type == "results"), key=lambda e: (e.date, e.key))
        groups: list[list[ScoredEvent]] = []
        for e in res:
            if groups and (e.date - groups[-1][-1].date).days <= 1:
                groups[-1].append(e)
            else:
                groups.append([e])
        for g in groups:
            if len(g) < 2:
                continue
            # the primary is dated on the group's FIRST day (a later member never lowers an earlier one's novelty: that would be
            # look-ahead); on that day the standalone filing is preferred, because it carries the numbers
            first_day = min(e.date for e in g)
            today = [e for e in g if e.date == first_day]
            filings = [e for e in today if e.kind == "filing"]
            standalone = [e for e in filings if "-CONSOLIDATED-" not in e.source_item_id] or filings or today
            primary = sorted(standalone, key=lambda e: (e.published_at or _MAX, e.key))[0]
            out[primary.key] = out[primary.key].model_copy(update={"effective_day": min(e.effective_day for e in today)})
            for e in g:
                if e.key != primary.key:
                    out[e.key] = out[e.key].model_copy(update={"novelty": 0.0, "linked_to": primary.key,
                                                               "flags": e.flags + ("same_results_event",)})
        earlier: list[tuple[str, str, date, str]] = []
        for e in sorted(evs, key=lambda e: (e.date, e.published_at or _MAX, e.key)):
            if e.kind == "news":
                nov, key = ctx.novelty_for(e.title, e.event_type, e.date, earlier)
                if nov < 1.0:
                    out[e.key] = out[e.key].model_copy(update={"novelty": nov, "linked_to": key, "flags": e.flags + ("repeat_of_earlier_news",)})
                earlier.append((e.title, e.event_type, e.date, e.key))
    return [out[e.key] for e in events]
