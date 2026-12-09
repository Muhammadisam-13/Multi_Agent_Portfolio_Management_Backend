"""Read-only check of the B3a starter portfolio on real prices (advisor build plan, task B3a2). NOT part of the app; an evaluation script.

It runs `app.advisor.starter.build_starter` unchanged, with no debate views, for a fixed list of requests (default: as_of 2026-12-08, goal balanced,
horizon 1-3 years, beginner, at PKR 100,000 / 1,000,000 / 5,000,000 x conservative / moderate / aggressive; then the PKR 1,000,000 moderate request
with the goals growth, income, stability and preserve) and reports, per run:
- how many stocks each screen removed: the scoring universe, the hard screens (avoid list, stale price, price limit, bonus / split break,
  liquidity, order size, fees), the goal filter and "not debatable" (counted over the whole scoring universe by the FIRST rule that removed a
  stock, as the plan's `exclusions` name it, plus every rule that would have removed it, and over the 25 debatable stocks alone); the
  candidates left; the walk's skips (correlation, group cap, one lot over the cap) and the lots dropped;
- the picks (ticker, lots, weight, cost, evidence depth), cash left (and its split), total fees, the portfolio's volatility and worst drawdown with
  the band label, the 80 % range, median, mean and share of draws with a loss, the weights method, the plan's notes, the variants' band labels,
  and the seconds `build_starter` took (with its two variants, as the app would call it).
Nothing is changed: no code, no setting, no threshold. Every number is dated (as_of) and names its source.

Added for decision D48 (after the B3a2 run): two more balanced requests at moderate (PKR 500,000 and 10,000,000; 15 in all, the first 13 as
before), invested / reserve / unallocated as shares of the amount, the unallocated-cash note, the minimum-position drops (R4_MIN_POSITION), the
band swap (P6), the time of the first call (it computes the indicators) apart from the others, a comparison of the three levels at PKR 1,000,000
balanced under P2's first setting (minimum variance, minimum variance, inverse volatility) on the same data in memory, and (P4) the suspected
bonus / split breaks of named tickers in the last HISTORY_LOOKBACK_DAYS trading days with the snapshot's items of the same ticker dated within
--match-days of each break (type, date and the first words of the text, printed to the console only, never written to the docs).
D49 made P2's first setting the default; the comparison now runs the OTHER setting (D48's blend when the data's settings are P2, P2 otherwise).

Data (one of):
    python scripts/advisor_starter_check.py --database [--snapshot demo-v5] [--json out.json]
    python scripts/advisor_starter_check.py --synthetic 40 --days 400                       # seeded synthetic fixture (tests)
--database reuses scripts/advisor_calibration.py's loading (candidates: the KSE-100 list `data/kse100_names.json` at the Mizan root plus
app/data/universe.json; prices: `database_frames`, Mizan's DbPrices.warm, one SELECT on evidence.prices) and then reads the snapshot's items
(one SELECT on evidence.items, checked against the stored item count and sha256, as Mizan's reader does) for `evidence_depth`. Both SELECTs go
through Mizan's pooled engine for the reader URL of the existing settings (backend/.env), so they share ONE database connection: the script
counts the connections the engine opens and stops if there is more than one, and sets every connection read-only (psycopg `read_only`) before
its first query. Nothing is written anywhere except the optional --json file. It prints counts, tickers and numbers only: never the URL, a
credential or any setting value.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Iterable, Mapping

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.advisor.data import AdvisorData  # noqa: E402
from app.advisor.starter import SCREEN_RULES, build_starter  # noqa: E402
from app.advisor.starter_service import code_advice, run_debates_and_explain  # noqa: E402
from app.advisor.starter_schemas import StarterPlan, StarterRequest  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.data.tickers import Universe  # noqa: E402
from app.portfolio.debates import DebateSource  # noqa: E402
from app.portfolio.market import MarketData  # noqa: E402
from app.portfolio.risk import LEVELS  # noqa: E402

AS_OF = date(2026, 12, 8)
AMOUNTS = (100_000, 1_000_000, 5_000_000)
EXTRA_GOALS = ("growth", "income", "stability", "preserve")        # at PKR 1,000,000 moderate
EXTRA_AMOUNTS = (500_000, 10_000_000)                             # D48: balanced, moderate
BREAK_TICKERS = ("POL", "AKBL", "BAFL", "NBP")                    # D48 P4: removed by the bonus / split screen in the B3a2 run
P2_FIRST = {"conservative": "min_variance", "moderate": "min_variance", "aggressive": "inverse_vol"}
BLEND = {"conservative": "blend", "moderate": "blend", "aggressive": "blend"}          # D48's fallback, an option since D49
BASE = dict(goal="balanced", horizon="1_3y", experience="beginner")
REMOVAL_RULES = ("R1_UNIVERSE",) + SCREEN_RULES + ("R1_GOAL_FILTER",)
SKIP_RULES = ("R2_CORRELATION", "R2_GROUP_CAP", "R4_MIN_POSITION", "R4_LOTS")


def requests(as_of: date = AS_OF) -> list[StarterRequest]:
    """The 9 grid requests (amount x level, goal balanced), the 4 other goals at PKR 1,000,000 moderate, then (D48) PKR 500,000 and 10,000,000
    balanced moderate, in that order."""
    out = [StarterRequest(amount_pkr=a, risk_level=lv, as_of=as_of, **BASE) for a in AMOUNTS for lv in LEVELS]
    out += [StarterRequest(amount_pkr=1_000_000, risk_level="moderate", as_of=as_of, **{**BASE, "goal": g}) for g in EXTRA_GOALS]
    out += [StarterRequest(amount_pkr=a, risk_level="moderate", as_of=as_of, **BASE) for a in EXTRA_AMOUNTS]
    return out


def _trace_tickers(plan: StarterPlan, rule: str) -> list[str]:
    return next((list(t.tickers) for t in plan.trace if t.rule == rule), [])


def summarize(plan: StarterPlan, debatable: Iterable[str], seconds: float) -> dict:
    """Counts, tickers and numbers of one plan (nothing else). `debatable`: the debate universe (universe.json)."""
    deb = set(debatable)
    first = Counter(e.rule for e in plan.exclusions)
    anyhit = Counter(r for e in plan.exclusions for r in e.rules)
    first_deb = Counter(e.rule for e in plan.exclusions if e.ticker in deb)
    removed = {r: {"first": first.get(r, 0), "any": anyhit.get(r, 0), "debatable_first": first_deb.get(r, 0)} for r in REMOVAL_RULES}
    excluded_debatable = {e.ticker: e.rule for e in sorted(plan.exclusions, key=lambda e: e.ticker) if e.ticker in deb}
    candidates = _trace_tickers(plan, "R1_DEBATABLE")
    skips = {r: [s.ticker for s in plan.skips if s.rule == r] for r in SKIP_RULES}
    picks = [{"ticker": p.ticker, "rank": p.rank, "lots": p.lots, "shares": p.shares, "price": p.price_pkr, "weight_pct": round(100 * p.weight, 2),
              "target_weight_pct": round(100 * p.target_weight, 2), "cost_pkr": p.cost_pkr, "fees_pkr": p.fees.total_pkr,
              "evidence_depth": p.evidence_depth, "max_corr": p.max_corr_with_picks, "group": (p.sector_proxy or "").split(" ")[0], "score": p.overall_score}
             for p in plan.picks]
    risk = None
    if plan.risk:
        risk = {"vol_pct": plan.risk.volatility_pct, "drawdown_pct": plan.risk.worst_drawdown_1y_pct, "band": plan.risk.band.get("label"),
                "days": plan.risk.days, "first": plan.risk.first_date.isoformat(), "last": plan.risk.last_date.isoformat()}
    oc = None
    if plan.outcomes:
        o = plan.outcomes
        oc = {"p10_pct": o.p10_pct, "p90_pct": o.p90_pct, "median_pct": o.median_pct, "mean_pct": o.mean_pct, "share_loss": o.share_loss,
              "days_requested": o.days_requested, "days_simulated": o.days_simulated, "draws": o.draws}
    variants = {k: {"level": v.risk_level, "picks": len(v.picks), "band": v.risk.band.get("label") if v.risk else None,
                    "vol_pct": v.risk.volatility_pct if v.risk else None} for k, v in plan.variants.items()}
    return {"as_of": plan.as_of.isoformat(), "price_source": plan.price_source, "amount_pkr": plan.amount_pkr, "risk_level": plan.risk_level,
            "goal": plan.goal, "horizon": plan.horizon, "experience": plan.experience, "status": plan.status, "seconds": round(seconds, 2),
            "scoring_universe": len(candidates) + sum(first.values()) - first.get("R1_UNIVERSE", 0) + plan.scored_not_debated_total,
            "removed": removed, "not_debatable": plan.scored_not_debated_total, "candidates": len(candidates), "candidate_tickers": candidates,
            "excluded_debatable": excluded_debatable, "n_target": plan.n_positions_target, "skips": skips,
            # added after the first real run (B3a2): the plan's own reason texts (dates and numbers only) for the debatable stocks removed or skipped
            "excluded_debatable_reasons": {e.ticker: e.reason for e in sorted(plan.exclusions, key=lambda e: e.ticker) if e.ticker in deb},
            "skip_reasons": {s.ticker: s.reason for s in plan.skips},
            "lots_dropped": _trace_tickers(plan, "R4_LOTS"), "picks": picks, "invested_pkr": plan.invested_pkr, "fees_pkr": plan.total_fees_pkr,
            "cash_left_pkr": plan.cash_left_pkr, "cash_reserve_pkr": plan.cash.reserve_pkr, "cash_caps_pkr": plan.cash.unallocated_by_caps_pkr,
            "cash_rounding_pkr": plan.cash.lot_rounding_pkr, "weights_method": plan.weights_method, "risk": risk, "outcomes": oc,
            "tranches": len([t for t in plan.tranches if t.kind == "initial"]), "variants": variants, "notes": list(plan.notes),
            # added for D48
            "requested_level": plan.band_swap.requested_level if plan.band_swap else plan.risk_level,
            "invested_pct": round(100 * plan.invested_pkr / plan.amount_pkr, 2),
            "reserve_pct": round(100 * plan.cash.reserve_pkr / plan.amount_pkr, 2),
            "unallocated_pct": round(100 * plan.cash.unallocated_by_caps_pkr / plan.amount_pkr, 2),
            "rounding_pct": round(100 * plan.cash.lot_rounding_pkr / plan.amount_pkr, 2),
            "fees_pct": round(100 * plan.total_fees_pkr / plan.amount_pkr, 3),
            "unallocated_note": plan.cash.unallocated_note,
            "band_swap": plan.band_swap.model_dump() if plan.band_swap else None,
            "band_swap_trace": next((t.text for t in plan.trace if t.rule == "R7_BAND_SWAP"), None),
            # added for D49: the volatility retry and the recommended flag
            "recommended": plan.recommended, "not_recommended_reason": plan.not_recommended_reason,
            "vol_retry": plan.vol_retry.model_dump() if plan.vol_retry else None,
            "held_vol_pct": round(100 * plan.cash.held_for_volatility_pkr / plan.amount_pkr, 2)}


def run_all(data: AdvisorData, reqs: list[StarterRequest], settings: Settings | None = None, variants: bool = True) -> list[dict]:
    """build_starter for every request (no debate views), timed. The ScoreBook and the AsOfView (indicators, D48 P5) are kept per as_of by
    AdvisorData, so the first call pays for the indicators and the others reuse them."""
    out = []
    for r in reqs:
        t0 = time.perf_counter()
        plan = build_starter(r, data, settings=settings, variants=variants)
        out.append(summarize(plan, data.universe.tickers(), time.perf_counter() - t0))
    return out


class _NoRuns:
    """B3c: a debate repository with no stored runs (the debate stage is stubbed: nothing is read from the trader's store)."""

    def list(self, ticker: str, limit: int = 500) -> list:
        return []


STUB_REASON = "stubbed for this check: no model and no stored runs"


def run_advice_all(data: AdvisorData, reqs: list[StarterRequest]) -> list[dict]:
    """B3c: for every request, the route's two stages as the app would run them, with the debate stage stubbed (no model, no stored run, no new
    debate; the explanation is the template). Stage 1 is timed as `post_starter` does (`build_starter` with its variants); stage 2 is
    `run_debates_and_explain` unchanged. Adds, to each plan's summary, what the advice says: left_plan, the retry, the promotion, the explanation."""
    out = []
    for i, r in enumerate(reqs):
        t0 = time.perf_counter()
        plan = build_starter(r, data)
        secs = time.perf_counter() - t0
        first = code_advice("b3c", r, plan, data.settings, secs)
        source = DebateSource(_NoRuns(), data.settings, None, None, stored_only=True, off_reason=STUB_REASON)
        final = run_debates_and_explain(first, data, source, None, data.settings, None, STUB_REASON, STUB_REASON)
        row = summarize(plan, data.universe.tickers(), secs)
        fp = final.plan
        det = final.explanation_detail
        row["advice"] = {"stage": final.stage, "plan_status": fp.status, "same_picks": [p.ticker for p in fp.picks] == [p.ticker for p in plan.picks],
                         "final_recommended": fp.recommended, "final_not_recommended_reason": fp.not_recommended_reason,
                         "final_band_swap": fp.band_swap.model_dump() if fp.band_swap else None,
                         "final_vol_retry": fp.vol_retry.model_dump() if fp.vol_retry else None,
                         "left_plan": [x.model_dump() for x in final.left_plan], "swaps": [x.model_dump() for x in final.swaps],
                         "new_debates": final.new_debates, "stored_debates": final.stored_debates,
                         "explanation_source": final.explanation_source,
                         "explanation_check": ("passed" if det.check.passed else "FAILED: " + "; ".join(det.check.problems)) if det is not None else None,
                         "explanation_words": len((final.explanation or "").split()), "timings_s": final.timings_s,
                         "first_plan": i == 0}
        out.append(row)
    return out


def other_weights(data: AdvisorData) -> dict[str, str]:
    """The weighting to compare with (D49): the blend when the data's settings are P2 (the default since D49), P2 otherwise."""
    return dict(BLEND) if data.settings.advisor_starter_weights == P2_FIRST else dict(P2_FIRST)


def compare_p2_first(data: AdvisorData, as_of: date, weights: dict[str, str] | None = None) -> list[dict]:
    """The three levels at PKR 1,000,000 balanced under another weighting (default `other_weights`: D48's blend since D49 made P2 the
    default), on the same data in memory (no new read). The scorebook and the indicators are shared; only the weighting differs."""
    s = data.settings.model_copy(update={"advisor_starter_weights": weights or other_weights(data)})
    reqs = [StarterRequest(amount_pkr=1_000_000, risk_level=lv, as_of=as_of, **BASE) for lv in LEVELS]
    return run_all(data, reqs, settings=s, variants=False)


def break_report(data: AdvisorData, tickers: Iterable[str], as_of: date, match_days: int = 15) -> dict:
    """D48 P4: each ticker's suspected bonus / split breaks in the last HISTORY_LOOKBACK_DAYS trading days to as_of (as the screen sees them),
    and the snapshot's items of that ticker dated within match_days calendar days of each break (type, date, the first words of the text).
    Investigation only: the screen is not changed."""
    from datetime import timedelta

    view = data.as_of_view(as_of)
    L = data.settings.history_lookback_days
    out = {}
    for t in tickers:
        f = view.frame(t)
        if f is None or not len(f):
            out[t] = {"error": "no prices"}
            continue
        first = f["date"].iloc[max(0, len(f) - L)]
        evs = [e for e in view.breaks(t) if e.date >= first]
        items = [i for i in data._by_ticker.get(t, []) if i.kind != "price" and i.date <= as_of]
        rows = []
        for e in evs:
            near = sorted((i for i in items if abs((i.date - e.date).days) <= match_days), key=lambda i: i.date)
            rows.append({"date": e.date.isoformat(), "prev_close": e.prev_close, "close": e.close, "raw_move_pct": e.raw_move_pct,
                         "limit_pct": e.limit_pct, "factor": e.factor, "residual_pct": e.residual_pct, "matched": e.matched, "label": e.label,
                         "items_near": [{"id": i.id, "kind": i.kind, "mizan_type": (i.details or {}).get("mizan_type"), "date": i.date.isoformat(),
                                         "days_from_break": (i.date - e.date).days, "text_start": " ".join(i.text.split()[:18])} for i in near]})
        out[t] = {"window_from": first.isoformat(), "breaks_all_history": len(view.breaks(t)), "breaks_in_window": rows}
    return out


# --- input ------------------------------------------------------------------------------------------------------------------------------
class ConnectionGuard:
    """Counts the connections Mizan's pooled engine opens and makes each one read-only before its first query (psycopg `read_only`)."""

    def __init__(self, url: str):
        from sqlalchemy import event
        from mizan.data.evidence_db import _engine          # the engine DbPrices and _pooled_query use for this URL (created once)

        self.opened = 0
        self.engine = _engine(url)

        def on_connect(dbapi_conn, _record) -> None:
            self.opened += 1
            if self.opened > 1:
                raise SystemExit("a second database connection was about to open; stopped (this check allows one)")
            if dbapi_conn.info.transaction_status != 0:     # psycopg TransactionStatus.IDLE
                dbapi_conn.rollback()
            dbapi_conn.read_only = True

        event.listen(self.engine, "connect", on_connect, insert=True)


def database_items(url: str, snapshot: str, guard: ConnectionGuard) -> list:
    """The snapshot's items from evidence.items, checked against the stored count and sha256 (Mizan's rule), on the pooled connection."""
    from mizan.data.evidence_db import SCHEMA, _pooled_query, jsonl_bytes
    from mizan.schemas import EvidenceItem as MizanItem

    head = _pooled_query(url, f"SELECT item_count, items_sha256 FROM {SCHEMA}.snapshots WHERE name = %s", (snapshot,))
    if not head:
        raise SystemExit(f"snapshot {snapshot} is not in the database")
    rows = _pooled_query(url, f"SELECT id, ticker, source, type, date, text FROM {SCHEMA}.items WHERE snapshot_name = %s", (snapshot,))
    ro = _pooled_query(url, "SHOW transaction_read_only", ())
    items = [MizanItem(id=r[0], ticker=r[1], source=r[2], type=r[3], date=r[4], text=r[5]) for r in rows]
    count, sha = head[0]
    if len(items) != count or hashlib.sha256(jsonl_bytes(items)).hexdigest() != sha:
        raise SystemExit(f"snapshot {snapshot}: items do not match the stored count / hash")
    print(f"snapshot {snapshot}: {len(items)} items, hash checked; session read-only: {ro[0][0]}; connections opened: {guard.opened}")
    return items


def database_data(snapshot: str) -> AdvisorData:
    from app.bridge.mizan import ensure_mizan_importable, to_trader_item
    from app.data.tickers import load_universe
    from scripts.advisor_calibration import database_frames, load_names

    settings = Settings()                       # the existing settings (backend/.env); nothing from them is printed
    ensure_mizan_importable(settings.mizan_root)
    names = load_names(settings)
    universe = load_universe()
    debate = sorted(universe.tickers())
    candidates = sorted(names) or debate
    guard = ConnectionGuard(settings.mizan_database_url)
    t0 = time.perf_counter()
    frames, source = database_frames(settings, sorted(set(candidates) | set(debate)))
    print(f"read {len(frames)} tickers' prices ({source}) in {time.perf_counter() - t0:.1f} s; connections opened: {guard.opened}")
    t0 = time.perf_counter()
    items = [to_trader_item(i) for i in database_items(settings.mizan_database_url, snapshot, guard)]
    print(f"items read and converted in {time.perf_counter() - t0:.1f} s")
    if guard.opened != 1:
        raise SystemExit(f"{guard.opened} database connections were opened; this check allows one")
    return AdvisorData(MarketData(frames, source, settings), items, settings, f"mizan:{snapshot}", universe, candidates)


def synthetic_data(n_stocks: int, days: int, n_debatable: int = 25) -> AdvisorData:
    from app.data.tickers import IndexInfo, TickerInfo
    from scripts.advisor_ic import synthetic_frames

    settings = Settings(_env_file=None)         # never reads backend/.env
    frames = synthetic_frames(n_stocks, days)
    deb = sorted(frames)[:n_debatable]
    uni = Universe(tuple(TickerInfo(t, f"{t} (synthetic)", (t,), "synthetic") for t in deb), (IndexInfo("KSE100", "KSE-100", "benchmark"),))
    src = f"synthetic fixture ({n_stocks} stocks, {days} days, seeded)"
    return AdvisorData(MarketData(frames, src, settings), [], settings, "synthetic", uni, sorted(frames))


# --- printing ---------------------------------------------------------------------------------------------------------------------------
SHORT = {"R1_UNIVERSE": "universe", "R1_AVOID": "avoid", "R1_STALE": "stale", "R1_LIMIT": "limit", "R1_BREAK": "split", "R1_LIQUIDITY": "liquidity",
         "R1_ORDER_SIZE": "order", "R1_FEES": "fees", "R1_GOAL_FILTER": "goal"}


def print_run(r: Mapping) -> None:
    print(f"\n== PKR {r['amount_pkr']:,.0f} {r['risk_level']} {r['goal']} ({r['horizon']}, {r['experience']}), as_of {r['as_of']}, "
          f"{r['price_source']}: {r['status']}, {r['seconds']} s")
    rm = r["removed"]
    print("  removed (first rule / any rule / debatable first): " + "; ".join(
        f"{SHORT[k]} {v['first']}/{v['any']}/{v['debatable_first']}" for k, v in rm.items()) + f"; not debatable {r['not_debatable']}")
    print(f"  candidates {r['candidates']} ({', '.join(r['candidate_tickers'])}); target {r['n_target']}")
    if r["excluded_debatable"]:
        print("  debatable excluded: " + ", ".join(f"{t} {SHORT.get(k, k)}" for t, k in r["excluded_debatable"].items()))
        for t, why in r.get("excluded_debatable_reasons", {}).items():
            print(f"    {t}: {why}")
    print("  skips: " + "; ".join(f"{k} {len(v)} ({', '.join(v)})" for k, v in r["skips"].items()) + f"; lots dropped {r['lots_dropped']}")
    for p in r["picks"]:
        print(f"    {p['ticker']:<7} rank {p['rank']:>2} lots {p['lots']:>6} @ {p['price']:>9,.2f}  weight {p['weight_pct']:>5.2f} % "
              f"(target {p['target_weight_pct']:.2f})  cost {p['cost_pkr']:>12,.2f}  fees {p['fees_pkr']:>8,.2f}  {p['evidence_depth']}  "
              f"maxcorr {p['max_corr']}  {p['group']}")
    if r.get("band_swap"):
        b = r["band_swap"]
        print(f"  BAND SWAP: requested {b['requested_level']} (vol {b['requested_volatility_pct']} %, dd {b['requested_drawdown_pct']} %, "
              f"{b['requested_label']}) -> shown {b['shown_level']} (vol {b['shown_volatility_pct']} %, dd {b['shown_drawdown_pct']} %, "
              f"{b['shown_label']} for the requested band)")
    elif r.get("band_swap_trace"):
        print(f"  band swap: {r['band_swap_trace']}")
    if r.get("vol_retry"):
        v = r["vol_retry"]
        print(f"  VOLATILITY RETRY ({'used' if v['used'] else 'not used'}): scale {v['scale']}, vol {v['before_volatility_pct']} -> "
              f"{v['after_volatility_pct']} %, dd {v['before_drawdown_pct']} -> {v['after_drawdown_pct']} % ({v['after_label']})")
    if not r.get("recommended", True):
        print(f"  NOT RECOMMENDED: {r['not_recommended_reason']}")
    print(f"  shares of the amount: invested {r['invested_pct']} %, reserve {r['reserve_pct']} %, unallocated {r['unallocated_pct']} %, "
          f"held for volatility {r.get('held_vol_pct', 0)} %, rounding {r['rounding_pct']} %, fees {r['fees_pct']} %")
    print(f"  invested {r['invested_pkr']:,.2f}; fees {r['fees_pkr']:,.2f}; cash left {r['cash_left_pkr']:,.2f} (reserve {r['cash_reserve_pkr']:,.2f}, "
          f"caps {r['cash_caps_pkr']:,.2f}, rounding {r['cash_rounding_pkr']:,.2f})")
    print(f"  weights: {r['weights_method']}")
    if r["risk"]:
        k = r["risk"]
        print(f"  risk: vol {k['vol_pct']} %, worst drawdown {k['drawdown_pct']} % -> {k['band']} ({k['days']} days {k['first']} to {k['last']})")
    if r["outcomes"]:
        o = r["outcomes"]
        print(f"  outcomes over {o['days_simulated']} days: 80 % range {o['p10_pct']} to {o['p90_pct']} %, median {o['median_pct']}, mean "
              f"{o['mean_pct']}, loss in {100 * o['share_loss']:.1f} % of {o['draws']} draws")
    print("  variants: " + "; ".join(f"{k} {v['level']} {v['picks']} picks {v['band']} vol {v['vol_pct']}" for k, v in r["variants"].items()))
    for n in r["notes"]:
        print(f"  note: {n}")
    a = r.get("advice")
    if a:
        print(f"  ADVICE ({a['stage']}, plan {a['plan_status']}, same picks as the code plan: {a['same_picks']}, recommended {a['final_recommended']}); "
              f"explanation {a['explanation_source']} ({a['explanation_words']} words, check {a['explanation_check']}); stage times {a['timings_s']}")
        for x in a["left_plan"]:
            print(f"    left_plan {x['ticker']} (rank {x['rank']}): {x['reason']}")
        if not a["left_plan"]:
            print("    left_plan: empty")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--database", action="store_true")
    src.add_argument("--synthetic", type=int, metavar="N_STOCKS")
    ap.add_argument("--days", type=int, default=400)
    ap.add_argument("--snapshot", default="demo-v5")
    ap.add_argument("--as-of", type=date.fromisoformat, default=AS_OF)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--break-tickers", nargs="*", default=list(BREAK_TICKERS))
    ap.add_argument("--match-days", type=int, default=15)
    ap.add_argument("--advice", action="store_true", help="B3c: run the route's two stages per request with the debate stage stubbed (no model, no stored runs)")
    ap.add_argument("--warm", action="store_true", help="D49: warm the as_of first (as the trader API does at startup) and time it apart")
    a = ap.parse_args(argv)
    data = database_data(a.snapshot) if a.database else synthetic_data(a.synthetic, a.days)
    t0 = time.perf_counter()
    if a.warm:                                  # D49: the API's warm-up (AdvisorData.warm), then the first plan is timed as a request would see it
        w = data.warm(a.as_of)
        print(f"warm-up at {a.as_of}: {w['stocks']} stocks, scorebook {w['scorebook_s']:.2f} s, total {w['seconds']:.2f} s")
        t0 = time.perf_counter()
    book = data.scorebook(a.as_of)
    print(f"scorebook at {a.as_of}: {len(book.universe)} scored, {len(book.excluded)} not scored, {time.perf_counter() - t0:.2f} s")
    res = run_advice_all(data, requests(a.as_of)) if a.advice else run_all(data, requests(a.as_of))
    for r in res:
        print_run(r)
    secs = [r["seconds"] for r in res]
    print(f"\ntime per plan (with variants): first {secs[0]:.2f} s ({'after the warm-up' if a.warm else 'computes the indicators'}), others {min(secs[1:]):.2f} to {max(secs[1:]):.2f} s "
          f"(mean {sum(secs[1:]) / len(secs[1:]):.2f} s)")
    cmp_ = compare_p2_first(data, a.as_of)
    other = "D48's blend" if other_weights(data) == BLEND else "P2's first setting (aggressive inverse volatility)"
    print(f"\n{other}, PKR 1,000,000 balanced, no variants:")
    for r in cmp_:
        k = r["risk"] or {}
        print(f"  {r['risk_level']:<12} picks {len(r['picks'])} vol {k.get('vol_pct')} % dd {k.get('drawdown_pct')} % {k.get('band')} "
              f"invested {r['invested_pct']} % unallocated {r['unallocated_pct']} %; {r['weights_method'][:60]}")
    brk = break_report(data, a.break_tickers, a.as_of, a.match_days) if a.break_tickers else {}
    for t, b in brk.items():
        print(f"\nbreaks {t}: " + (b.get("error") or f"{len(b['breaks_in_window'])} in the window from {b['window_from']} "
                                                  f"({b['breaks_all_history']} in the whole history)"))
        for e in b.get("breaks_in_window", []):
            print(f"  {e['label']}")
            for i in e["items_near"]:
                print(f"    {i['days_from_break']:+d} d {i['date']} {i['mizan_type'] or i['kind']}: {i['text_start']}")
    if a.json:
        a.json.write_text(json.dumps({"runs": res, "p2_first": cmp_, "breaks": brk}, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
