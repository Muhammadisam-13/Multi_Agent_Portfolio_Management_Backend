"""Build questions.jsonl (inputs) and outcomes.jsonl (what happened later) from a snapshot.

    python -m testkit.make_questions --snapshot psx-full-2026-11 [--force]

Selection rule (written here BEFORE the outcomes were computed, and it takes no outcome as input):
  * tickers: OGDC, HBL, LUCK, FFC, HUBC, PPL (six liquid names from six sectors; the same names the qualitative data was first collected for);
  * as_of dates: the last PSX trading day on or before each of 2026-09-16, 09-30, 10-14, 10-23 and 11-04 that all six tickers share (tone, filings and
    announcements exist from August, so every bundle can hold some qualitative items; 11-04 leaves 5 trading days before the snapshot ends);
  * horizon: HORIZONS[(ticker index + date index) % 3], so 10 questions each for 1, 2 and 5 trading days.
Outcome: the snapshot's close of the as_of day against its close `horizon_days` trading days later (the ticker's own price items), in percent; up / down
when beyond +-0.5 %, else flat. Every question must have all its horizon days of prices inside the snapshot (asserted).
"""

import argparse
import sys
from datetime import date

from app.agents.debate import build_debate_context
from app.core.config import Settings
from app.evidence.store import EvidenceStore
from testkit.schema import (FLAT_BAND_PCT, HORIZONS, OUTCOMES, QUESTIONS, Outcome, Question, realised_direction, write_jsonl)

TICKERS = ("OGDC", "HBL", "LUCK", "FFC", "HUBC", "PPL")
TARGET_DATES = (date(2026, 9, 16), date(2026, 9, 30), date(2026, 10, 14), date(2026, 10, 23), date(2026, 11, 4))
RULE = ("tickers OGDC HBL LUCK FFC HUBC PPL; as_of = last common trading day on or before 2026-09-16, 09-30, 10-14, 10-23, 11-04; "
        "horizon = (1, 2, 5)[(ticker index + date index) % 3]; chosen before outcomes were computed")


def load_store(snapshot: str) -> EvidenceStore:
    return EvidenceStore.load(Settings(_env_file=None, snapshot_name=snapshot))


def price_series(store: EvidenceStore, ticker: str) -> list[tuple[date, float]]:
    return sorted((i.date, float(i.value)) for i in store.index.for_ticker(ticker) if i.kind == "price" and i.value is not None)


def question_text(ticker: str, as_of: date, horizon: int) -> str:
    days = f"{horizon} trading day" + ("s" if horizon > 1 else "")
    return (f"After the PSX close on {as_of.isoformat()}, will the share price of {ticker} close higher, lower or about flat "
            f"(within {FLAT_BAND_PCT} %) {days} later, compared with its close on {as_of.isoformat()}?")


def common_dates(store: EvidenceStore, tickers=TICKERS) -> list[date]:
    sets = [{d for d, _ in price_series(store, t)} for t in tickers]
    return sorted(set.intersection(*sets))


def pick_dates(days: list[date], targets=TARGET_DATES) -> list[date]:
    out = []
    for t in targets:
        ok = [d for d in days if d <= t]
        if not ok:
            raise ValueError(f"no common trading day on or before {t}")
        out.append(ok[-1])
    return out


def build(store: EvidenceStore, tickers=TICKERS, targets=TARGET_DATES) -> tuple[list[Question], list[Outcome]]:
    settings = Settings(_env_file=None)
    dates = pick_dates(common_dates(store, tickers), targets)
    sha = str(store.manifest.get("items_sha256", ""))
    qs: list[Question] = []
    outs: list[Outcome] = []
    n = 0
    for ti, t in enumerate(tickers):
        series = price_series(store, t)
        for di, d in enumerate(dates):
            n += 1
            h = HORIZONS[(ti + di) % 3]
            qid = f"Q{n:02d}"
            ctx = build_debate_context(store, t, d, h, settings)
            non_price = [i for i in ctx.bundle.items if i.kind in ("announcement", "filing", "news", "tone", "qual_score", "social", "insider", "fundamental")]
            qs.append(Question(id=qid, ticker=t, as_of=d, horizon_days=h, question=question_text(t, d, h), snapshot=store.snapshot_name,
                               snapshot_items_sha256=sha, bundle_items=len(ctx.bundle.items), bundle_non_price_items=len(non_price), selection_rule=RULE))
            idx = next(k for k, (day, _) in enumerate(series) if day == d)
            if idx + h >= len(series):
                raise ValueError(f"{qid} {t} {d}: fewer than {h} trading days of prices after as_of in snapshot {store.snapshot_name}")
            (bd, bc), (ed, ec) = series[idx], series[idx + h]
            move = round((ec / bc - 1) * 100, 4)
            outs.append(Outcome(id=qid, ticker=t, as_of=d, horizon_days=h, base_date=bd, base_close=bc, end_date=ed, end_close=ec, move_pct=move,
                                direction=realised_direction(move), snapshot=store.snapshot_name, snapshot_items_sha256=sha))
    return qs, outs


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--snapshot", required=True)
    p.add_argument("--force", action="store_true", help="overwrite existing questions.jsonl / outcomes.jsonl")
    a = p.parse_args(argv)
    if (QUESTIONS.exists() or OUTCOMES.exists()) and not a.force:
        print("questions.jsonl / outcomes.jsonl already exist; pass --force to rebuild them (answers recorded for the old ids would no longer match)", file=sys.stderr)
        return 2
    qs, outs = build(load_store(a.snapshot))
    write_jsonl(QUESTIONS, qs)
    write_jsonl(OUTCOMES, outs)
    print(f"wrote {len(qs)} questions to {QUESTIONS.name} (inputs only) and {len(outs)} outcomes to {OUTCOMES.name} (never shown to any model)")
    quant_only = [q.id for q in qs if q.bundle_non_price_items == 0]
    print(f"questions whose bundle holds no qualitative item (quant only): {len(quant_only)} {quant_only}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
