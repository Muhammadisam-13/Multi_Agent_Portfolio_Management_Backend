"""Fixtures for the testkit tests: a small synthetic store (never the real snapshot), questions, outcomes and answers."""

from datetime import date, datetime, timezone

from testkit.schema import Answer, AnswerClaim, Outcome, Question

ASKED = datetime(2026, 11, 14, 9, 30, tzinfo=timezone.utc)


def question(qid="Q01", ticker="OGDC", as_of=date(2026, 10, 30), horizon=2, **kw) -> Question:
    d = dict(id=qid, ticker=ticker, as_of=as_of, horizon_days=horizon, question=f"Will {ticker} close higher after {as_of}?", snapshot="synthetic",
             snapshot_items_sha256="synthetic-2026-11-11", bundle_items=10, bundle_non_price_items=3, selection_rule="test")
    d.update(kw)
    return Question(**d)


def outcome(qid="Q01", move=1.0, direction="up", as_of=date(2026, 10, 30), ticker="OGDC", horizon=2) -> Outcome:
    return Outcome(id=qid, ticker=ticker, as_of=as_of, horizon_days=horizon, base_date=as_of, base_close=100.0, end_date=date(2026, 11, 3),
                   end_close=100.0 * (1 + move / 100), move_pct=move, direction=direction, snapshot="synthetic", snapshot_items_sha256="synthetic-2026-11-11")


def answer(qid="Q01", source="claude", run=1, direction="up", conf=0.6, abstained=False, claims=None, **kw) -> Answer:
    d = dict(question_id=qid, source=source, run=run, model_name="test-model", asked_at_utc=ASKED, web_search=False, plan="free",
             direction="flat" if abstained else direction, abstained=abstained, confidence=conf, claims=claims or [])
    d.update(kw)
    return Answer(**d)


def claim(text, source="", fact_date=None) -> AnswerClaim:
    return AnswerClaim(text=text, source=source, fact_date=fact_date)
