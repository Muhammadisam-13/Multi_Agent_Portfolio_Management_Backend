"""Build a signal store from the local cache (Prompt 4b). Never fetches; calls the LLM only with --llm, within the per-run budget.

    python -m app.signals.build --name sig-2026-11-12 --tickers-file app/data/universe.json --start 2016-11-11 --end 2026-11-12 [--llm]

Steps: every cached qualitative item (app.data.qual.history) -> scoring (rules, lexicon, optional LM, LLM rubric for recent
unclassified items and news) -> card ids (append-only) -> abnormal returns per event from the cached raw prices and the KSE-100 ->
data/cache/signals/<name>/ (git-ignored). Prints the event-study table for calibration(--end) and the LLM tokens used; with
--usefulness-report writes the IC report (docs/signal-usefulness.md).
"""

import argparse
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from app.core.config import Settings, get_settings
from app.data.qual.collect import calendar_from_cache
from app.data.qual.history import collect_history
from app.data.qual.scoring.pipeline import score_evidence
from app.data.quant.calendar import TradingCalendar
from app.data.quant.corporate_actions import find_events
from app.data.quant.limits import PriceLimitSchedule, limits_for
from app.data.tickers import load_universe, read_tickers_file
from app.llm import get_llm
from app.signals.cards import CardIds
from app.signals.event_study import HORIZONS, Calibration, calibration, event_returns
from app.signals.store import write_store
from app.signals.usefulness import daily_level, event_level, report_markdown

SETTINGS_RECORDED = ("qual_llm_max_calls", "qual_llm_max_tokens", "qual_llm_batch_size", "qual_llm_max_output_tokens", "qual_llm_recent_days",
                     "qual_close_cutoff_pkt", "qual_half_life_days", "qual_credibility", "signals_min_cases", "signals_bootstrap_draws",
                     "price_source", "jump_tolerance_pct")


def load_closes(settings: Settings, symbols: list[str], end: date) -> dict[str, pd.Series]:
    out = {}
    folder = settings.data_dir / "cache" / "prices" / settings.price_source
    for s in symbols:
        f = folder / f"{s}.csv"
        if f.exists():
            df = pd.read_csv(f, usecols=["date", "close"])
            df["date"] = pd.to_datetime(df["date"]).dt.date
            df = df[df["date"] <= end].drop_duplicates("date", keep="last").sort_values("date")
            out[s] = pd.Series(df["close"].to_numpy(dtype=float), index=list(df["date"]))
    return out


def break_dates(settings: Settings, closes: dict[str, pd.Series]) -> dict[str, list[date]]:
    sched = PriceLimitSchedule(settings.price_limit_schedule)
    out = {}
    for t, s in closes.items():
        df = pd.DataFrame({"date": list(s.index), "close": s.to_numpy()})
        df["open"] = df["high"] = df["low"] = df["close"]
        out[t] = [e.date for e in find_events(df, limits_for(df["date"], settings.price_limit_pct, sched), settings.jump_tolerance_pct,
                                              settings.adjust_residual_pct)]
    return out


def table(cal: Calibration, counts: Counter) -> str:
    lines = [f"Event study as of {cal.as_of} (abnormal return = stock minus KSE-100, %; rule-typed primaries whose 5-day window ended "
             f"by then; {cal.events_considered} events). Fewer than {cal.min_cases} cases: not enough history, no expected move.",
             "", "| Event type / bucket | All events stored | Used (window ended, prices ok) | Event days | 1d mean | 1d 90 % CI | "
             "2d mean | 5d mean | 5d median | 5d 90 % CI | Status |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    keys = sorted(set(cal.entries) | set(counts))
    for k in keys:
        e = cal.entries.get(k)
        if e is None or e.status != "ok":
            lines.append(f"| {k} | {counts.get(k, 0)} | {e.n_cases if e else 0} | {e.n_event_days if e else 0} | - | - | - | - | - | - | "
                         f"not enough history |")
            continue
        h1, h2, h5 = (e.horizons[h] for h in HORIZONS)
        lines.append(f"| {k} | {counts.get(k, 0)} | {e.n_cases} | {e.n_event_days} | {h1.mean_pct:+.2f} | {h1.ci90_low_pct:+.2f} to "
                     f"{h1.ci90_high_pct:+.2f} | {h2.mean_pct:+.2f} | {h5.mean_pct:+.2f} | {h5.median_pct:+.2f} | {h5.ci90_low_pct:+.2f} to "
                     f"{h5.ci90_high_pct:+.2f} | ok |")
    return "\n".join(lines)


def main(argv=None, settings: Settings | None = None, llm=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--name", required=True)
    p.add_argument("--tickers-file", type=Path, required=True)
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--llm", action="store_true", help="score recent unclassified items and news with the LLM rubric (budgeted)")
    p.add_argument("--usefulness-report", type=Path, default=None)
    p.add_argument("--out-dir", type=Path, default=None)
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):          # Windows consoles default to cp1252; model text can hold any character
        sys.stdout.reconfigure(errors="replace")
    settings = settings or get_settings()
    out_dir = a.out_dir or settings.data_dir / "cache" / "signals"
    if (out_dir / a.name).exists():
        print(f"NOT WRITTEN: {out_dir / a.name} exists (stores are never overwritten)", file=sys.stderr)
        return 1
    universe = load_universe()
    tickers = read_tickers_file(a.tickers_file)
    calendar = TradingCalendar([d for d in calendar_from_cache(settings, universe).days if d <= a.end])
    hist = collect_history(settings, tickers, a.start, a.end, universe, calendar)
    closes = load_closes(settings, tickers + [universe.benchmark.code], a.end)
    index = closes.pop(universe.benchmark.code, None)
    if index is None:
        print("NOT WRITTEN: no cached KSE-100 history (needed for abnormal returns)", file=sys.stderr)
        return 1
    breaks = break_dates(settings, closes)
    if a.llm and llm is None:
        scoring = settings.model_copy(update={"llm_temperature": 0.2, "llm_max_output_tokens": settings.qual_llm_max_output_tokens})
        llm = get_llm(scoring)
    run = score_evidence(hist.items, settings, calendar, universe, closes, breaks, llm if a.llm else None, build_end=a.end)
    ids = CardIds(settings.data_dir / "cache" / "signals" / "card_ids.json")
    ids.assign(run.events)
    ids.save()
    sched = PriceLimitSchedule(settings.price_limit_schedule)
    returns = event_returns(run.events, closes, index, calendar, sched, settings.jump_tolerance_pct)
    tone = [i for i in hist.items if i.kind == "tone"]
    llm_use = {"model": run.llm.model or None, "requested_items": run.llm_requested, "scored_items": len(run.llm.scores),
               "from_cache": run.llm.cached, "calls": run.llm.calls, "prompt_tokens": run.llm.prompt_tokens,
               "completion_tokens": run.llm.completion_tokens, "budget_tokens_counted": run.budget.tokens if run.budget else 0,
               "budget_stopped": run.budget.stopped if run.budget else None,
               "not_scored": dict(Counter(run.llm.rejected.values())),
               "not_scored_detail": dict(Counter(v for k, v in run.llm.detail.items() if run.llm.rejected.get(k) != "history_rules_only"))}
    meta = {"created_utc": datetime.now(timezone.utc).isoformat(), "tickers": tickers, "window": [a.start.isoformat(), a.end.isoformat()],
            "sources": {k: {"status": v.status, "items": v.items, "by_kind": v.by_kind} for k, v in hist.sources.items()},
            "items_by_kind": dict(Counter(i.kind for i in hist.items)),
            "events_by_type": dict(sorted(Counter(e.event_type for e in run.events).items())),
            "events_by_classifier": dict(Counter(e.classified_by for e in run.events)),
            "events_by_rule": dict(Counter(e.rule for e in run.events).most_common()),
            "returns": {"rows": len(returns), "with_ar": sum(r.ar_pct is not None for r in returns),
                        "reasons": dict(Counter(r.reason for r in returns if r.reason))},
            "llm": llm_use, "settings": {k: getattr(settings, k) for k in SETTINGS_RECORDED}, "warnings": hist.warnings[:50]}
    folder = write_store(out_dir / a.name, run.events, returns, tone, calendar.days, ids.map, meta)
    cal = calibration(returns, a.end, settings.signals_min_cases, settings.signals_bootstrap_draws)
    counts = Counter(r.event_type for r in returns) + Counter(r.bucket for r in returns if r.bucket)
    print(f"wrote {folder}: {len(run.events)} scored events from {len(hist.items)} items; {len(returns)} event rows, "
          f"{meta['returns']['with_ar']} with abnormal returns")
    print("events by type:", meta["events_by_type"])
    print("LLM:", llm_use)
    print(table(cal, counts))
    if a.usefulness_report:
        half = settings.qual_half_life_days
        ev = event_level(run.events, returns)
        dl = daily_level(run.events, closes, index, calendar, sched, settings.jump_tolerance_pct, half, settings.signals_lookback_days,
                         start=a.start, end=a.end)
        a.usefulness_report.write_text(report_markdown(ev, dl, f"Computed {datetime.now(timezone.utc).date()} from store `{a.name}` "
                                                               f"({a.start} to {a.end})."), encoding="utf-8")
        print(f"usefulness report: {a.usefulness_report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
