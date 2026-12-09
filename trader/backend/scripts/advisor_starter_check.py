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
from app.advisor.starter_schemas import StarterPlan, StarterRequest  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.data.tickers import Universe  # noqa: E402
from app.portfolio.market import MarketData  # noqa: E402
from app.portfolio.risk import LEVELS  # noqa: E402

AS_OF = date(2026, 12, 8)
AMOUNTS = (100_000, 1_000_000, 5_000_000)
EXTRA_GOALS = ("growth", "income", "stability", "preserve")        # at PKR 1,000,000 moderate
BASE = dict(goal="balanced", horizon="1_3y", experience="beginner")
REMOVAL_RULES = ("R1_UNIVERSE",) + SCREEN_RULES + ("R1_GOAL_FILTER",)
SKIP_RULES = ("R2_CORRELATION", "R2_GROUP_CAP", "R4_LOTS")


def requests(as_of: date = AS_OF) -> list[StarterRequest]:
    """The 9 grid requests (amount x level, goal balanced) and the 4 other goals at PKR 1,000,000 moderate, in that order."""
    out = [StarterRequest(amount_pkr=a, risk_level=lv, as_of=as_of, **BASE) for a in AMOUNTS for lv in LEVELS]
    out += [StarterRequest(amount_pkr=1_000_000, risk_level="moderate", as_of=as_of, **{**BASE, "goal": g}) for g in EXTRA_GOALS]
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
            "tranches": len([t for t in plan.tranches if t.kind == "initial"]), "variants": variants, "notes": list(plan.notes)}


def run_all(data: AdvisorData, reqs: list[StarterRequest]) -> list[dict]:
    """build_starter for every request (no debate views, variants on), timed. The ScoreBook is built on the first call and cached per as_of."""
    out = []
    for r in reqs:
        t0 = time.perf_counter()
        plan = build_starter(r, data)
        out.append(summarize(plan, data.universe.tickers(), time.perf_counter() - t0))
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--database", action="store_true")
    src.add_argument("--synthetic", type=int, metavar="N_STOCKS")
    ap.add_argument("--days", type=int, default=400)
    ap.add_argument("--snapshot", default="demo-v5")
    ap.add_argument("--as-of", type=date.fromisoformat, default=AS_OF)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    data = database_data(a.snapshot) if a.database else synthetic_data(a.synthetic, a.days)
    t0 = time.perf_counter()
    book = data.scorebook(a.as_of)
    print(f"scorebook at {a.as_of}: {len(book.universe)} scored, {len(book.excluded)} not scored, {time.perf_counter() - t0:.2f} s")
    res = run_all(data, requests(a.as_of))
    for r in res:
        print_run(r)
    if a.json:
        a.json.write_text(json.dumps({"runs": res}, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
