"""Prompt 8 verification: suggestions for a sample profile at the dates and tickers of the stored debate runs, resolved from later data. NO model call.

    python -m app.portfolio.verify [--snapshot psx-full-2026-11] [--json out.json] [--no-record]

Sample profile: capital PKR 1,000,000, horizon 2 trading days, moderate, 500 OGDC bought at 300, target +0.5 %. For each stored run (OGDC 2026-10-30
2 days, DGKC 2026-06-15 5 days, PPL 2026-10-20 5 days) a suggestion is built at the profile's 2 days (a 5-day run is never used for 2 days) and, where the
run's horizon differs, again at the run's own horizon. Stored runs only (no model), older templates ALLOWED and named on the pick (the stored runs were
made with the v1 prompts). The universe-wide shortlist of the same date is shown too. Outcomes are written to the database (suggestion rows and the debate
runs' outcome) unless --no-record. Nothing here is an accuracy claim.
"""

import argparse
import json
from datetime import date

from app.agents.storage import DebateRepository
from app.core.config import Settings
from app.data.tickers import load_universe
from app.db import make_engine
from app.eval.outcomes import resolve
from app.evidence.reader import SnapshotReader, resolve_snapshot_folder
from app.portfolio.builder import build_suggestion
from app.portfolio.debates import DebateSource
from app.portfolio.market import MarketData
from app.portfolio.schemas import Holding, PortfolioSuggestion, Profile
from app.portfolio.tables import PortfolioRepository

CASES = [("OGDC", date(2026, 10, 30), 2), ("DGKC", date(2026, 6, 15), 5), ("PPL", date(2026, 10, 20), 5)]


def sample_profile(h: int = 2) -> Profile:
    return Profile(capital_pkr=1_000_000, horizon_days=h, target_return_pct=0.5, max_loss_per_trade_pct=1.0, max_loss_per_day_pct=2.0,
                   risk_level="moderate", experience_level="beginner", max_stocks=5, holdings=[Holding(ticker="OGDC", quantity=500, avg_buy_price=300)])


def _p(x, d=2, pct=False):
    if x is None:
        return "n/a"
    return f"{x * 100:.{d}f} %" if pct else f"{x:,.{d}f}"


def render(sug: PortfolioSuggestion, outcome: dict | None) -> str:
    L = [f"=== suggestion {sug.suggestion_id[:8]}  as of {sug.as_of}  horizon {sug.horizon_days} d  level {sug.level}  snapshot {sug.snapshot}",
         f"    equity {sug.equity_pkr:,.0f} PKR (capital {sug.capital_pkr:,.0f} + holdings at the last close); risk {sug.risk_level}; model calls {sug.model_calls}",
         f"    notice: {sug.notice}"]
    for a in sug.actions:
        L.append(f"  {a.ticker:6s} {a.action:9s} qty {a.quantity:>5} (held {a.held_quantity})  ref {a.reference_price} [{a.reference_label}]  stop {a.stop_price}  "
                 f"target {a.target_price}  weight after {_p(a.weight_after, 1, True)}  planned loss at stop {_p(a.planned_loss_at_stop_pkr, 0)} PKR"
                 + (f"  binding cap {a.binding_cap}" if a.binding_cap else ""))
        if a.fees:
            L.append(f"         fees {a.fees.side}: {a.fees.total_pkr:,.2f} PKR on {a.fees.value_pkr:,.2f}")
        for r in a.reasons:
            L.append(f"         reason: {r.text}  [{', '.join(r.evidence_ids)}]")
        d = a.debate
        if d:
            L.append(f"         debate: {d.source} {d.run_id or ''} {d.reason}")
            if d.run_id:
                pp, fp = d.plain_prediction, d.final_prediction
                L.append(f"           plain {d.plain_direction} (the debate's own move {pp.expected_move_pct:+.2f} % and range {pp.range_low_pct:+.2f}..{pp.range_high_pct:+.2f}: "
                         f"not used for any return; conf {pp.confidence:.2f}); retried {d.retried_direction}; final {d.final_direction} (conf {fp.confidence:.2f}); "
                         f"contested {d.contested}; {d.faithfulness}; scores {d.scores}")
            if d.template_note:
                L.append(f"           templates: {d.template_note}")
        h = a.history
        if h:
            L.append(f"         history ({h.source})")
            L.append(f"         history {h.window_first}..{h.window_last} ({h.baserate_id}): {h.n_windows} windows, close-to-close p10 {h.p10_pct:+.2f} % / median "
                     f"{h.median_pct:+.2f} % / p90 {h.p90_pct:+.2f} %, mean {h.mean_pct:+.2f} %, share up {_p(h.share_up, 1, True)}")
            L.append(f"         path walk ({h.n_paths} entries at the next open): target first {_p(h.share_target_first, 1, True)}, stop first "
                     f"{_p(h.share_stop_first, 1, True)}, neither {_p(h.share_neither, 1, True)}; net after fees mean {h.mean_net_return_pct:+.2f} % "
                     f"(p10 {h.p10_net_return_pct:+.2f} %, p90 {h.p90_net_return_pct:+.2f} %); mean adverse excursion {h.mean_adverse_excursion_pct:+.2f} %, "
                     f"worst {h.worst_adverse_excursion_pct:+.2f} %")
        for w in a.warnings:
            L.append(f"         warning: {w}")
    p = sug.portfolio
    if p.available:
        L.append(f"  portfolio: positions {p.positions}; cash after {p.cash_after_pkr:,.0f}; {p.n_draws} draws over {p.n_distinct_windows} distinct windows "
                 f"(~{p.n_non_overlapping} non-overlapping, {p.first_date}..{p.last_date}, block {p.block_days}, seed {p.seed})")
        L.append(f"             return on equity: mean {p.mean_pct:+.3f} %, median {p.median_pct:+.3f} %, p10 {p.p10_pct:+.3f} %, p90 {p.p90_pct:+.3f} %; "
                 f"share of losing windows {_p(p.share_loss, 1, True)}; 5th-percentile P&L {p.p5_pnl_pkr:,.0f} PKR; share reaching the target "
                 f"{_p(p.share_reach_target, 1, True)}; windows with a day over the daily limit {_p(p.share_days_over_daily_limit, 1, True)}; worst day "
                 f"{p.worst_day_pct_of_capital:+.2f} % of capital; planned loss if every stop hit {p.planned_loss_all_stops_pkr:,.0f} vs daily limit {p.daily_limit_pkr:,.0f}")
    else:
        L.append(f"  portfolio: not simulated ({p.reason})")
    L.append(f"  feasibility: {sug.feasibility}")
    for w in sug.warnings:
        L.append(f"  warning: {w}")
    if outcome:
        L.append(f"  OUTCOME (through {outcome['resolved_through']}):")
        for k in outcome["picks"]:
            L.append(f"    {k['ticker']:6s} {k['action']:9s} close {k['reference_price']} -> {k['end_close']} on {k['end_date']}: {k['return_pct']:+.2f} %; "
                     f"in history p10..p90 {k['in_history_range']}; in final range {k['in_final_range']}; first hit {k['first_hit']} ({k['exit_reason']} "
                     f"{k['exit_price']} on {k['exit_date']}); plain {k['plain_direction']} -> {k['plain_result']}; final {k['final_direction']} -> {k['final_result']}"
                     + (f"; net if bought {k['net_return_pct_if_bought']:+.2f} %" if k['net_return_pct_if_bought'] is not None else ""))
        po = outcome["portfolio"]
        L.append(f"    portfolio: P&L {po['pnl_pkr']:,.0f} PKR = {po['return_pct']:+.3f} % of equity; inside the simulated p10..p90 {po['in_simulated_range']}; "
                 f"reached the target {po['reached_target']}")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--snapshot", default="psx-full-2026-11")
    ap.add_argument("--json", default="")
    ap.add_argument("--no-record", action="store_true", help="do not write suggestions and outcomes to the database")
    a = ap.parse_args(argv)
    s = Settings(snapshot_name=a.snapshot, suggest_stored_only=True, suggest_accept_older_templates=True, llm_provider="fake")
    reader = SnapshotReader.load(resolve_snapshot_folder(s.snapshot_name, s.data_dir / "snapshots"))
    market = MarketData.from_reader(reader, load_universe().tickers(), s)
    eng = make_engine(s)
    drepo, prepo = DebateRepository(eng), PortfolioRepository(eng)
    dump = []
    for ticker, as_of, run_h in CASES:
        hs = [2] + ([run_h] if run_h != 2 else [])
        for h in hs:
            src = DebateSource(drepo, s, None, stored_only=True, accept_older=True)
            sug = build_suggestion(sample_profile(h), market, src, s, as_of=as_of, horizon=h, tickers=[ticker])
            out = resolve(sug, market, s, None if a.no_record else drepo, None)
            if not a.no_record:
                prepo.save_suggestion(sug)
                prepo.set_outcome(sug.suggestion_id, out)
            print(f"\n##### {ticker} {as_of}, horizon {h} (stored run horizon {run_h})")
            print(render(sug, out))
            dump.append({"case": [ticker, str(as_of), h], "suggestion": sug.model_dump(mode="json"), "outcome": out})
        src = DebateSource(drepo, s, None, stored_only=True, accept_older=True)
        wide = build_suggestion(sample_profile(2), market, src, s, as_of=as_of, horizon=2)
        top = ", ".join(f"{r.ticker} {r.risk_fit:.2f}{' (debated)' if r.debated else ''}" for r in wide.shortlist[:6])
        print(f"\n  universe-wide on {as_of} (2 d): {len(wide.shortlist)} screened, {len(wide.exclusions)} excluded "
              f"({', '.join(f'{e.ticker}: {e.code}' for e in wide.exclusions)}); top by risk fit: {top}; actions "
              f"{ {x.ticker: x.action for x in wide.actions} }")
        for x in wide.actions:
            print(f"    {x.ticker}: {x.action}: {x.reasons[0].text if x.reasons else ''}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(dump, f, indent=1, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
