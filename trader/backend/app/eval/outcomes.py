"""The outcome tracker (Prompt 8, D38): what the market did after a suggestion, recorded on the suggestion and on every debate run it used.

`resolve(suggestion, market, ...)` needs the `horizon` trading days after as_of to EXIST in the data for every ticker of the suggestion (no weekday guess);
otherwise it refuses (`OutcomeNotReady`, the API's 422) and records nothing. For each pick:
    realised close-to-close return (reference close -> close of the h-th trading day), inside the historical 10th-90th range, inside the debate's
    predicted range; the shared path walk (paths.walk: entry at the next open, the pick's stop and target, stop first on a tie, out at the h-th close):
    which came first and the net return of a buy; the plain and the final prediction's direction: "right", "wrong" or "no call" (an abstention or a
    flat call is not scored).
and for the portfolio: the realised return of the positions after the actions (held to the h-th close, fees included, on equity) against the simulated
10th-90th range. It records only what happened; it says nothing about accuracy beyond the counts (CLAUDE.md rule 10).
"""

from datetime import datetime, timezone

from app.agents.storage import DebateRepository
from app.core.config import Settings
from app.portfolio.fees import side_pct
from app.portfolio.market import MarketData
from app.portfolio.paths import walk
from app.portfolio.schemas import PortfolioSuggestion
from app.portfolio.tables import PortfolioRepository
from app.schemas import Prediction


class OutcomeNotReady(ValueError):
    """The data does not reach as_of + horizon trading days yet; the message names what is missing."""


def direction_result(p: Prediction | None, ret_pct: float) -> str:
    if p is None or p.abstained or p.direction == "flat":
        return "no call"
    if p.direction == "up":
        return "right" if ret_pct > 0 else "wrong"
    return "right" if ret_pct < 0 else "wrong"


def _dir(p: Prediction | None) -> str | None:
    if p is None:
        return None
    return "hold" if p.abstained or p.direction == "flat" else p.direction


def resolve(sug: PortfolioSuggestion, market: MarketData, settings: Settings, debate_repo: DebateRepository | None = None,
            repo: PortfolioRepository | None = None) -> dict:
    h = sug.horizon_days
    missing, bars_of = [], {}
    for a in sug.actions:
        bars = market.bars_after(a.ticker, sug.as_of, h)
        if len(bars) < h:
            missing.append(f"{a.ticker} has {len(bars)} of the {h} trading days after {sug.as_of} (its data ends {market.last_date_of(a.ticker)})")
        bars_of[a.ticker] = bars
    if missing:
        raise OutcomeNotReady("cannot resolve yet: " + "; ".join(missing) + f". Snapshot {market.name}; nothing was recorded.")
    picks = []
    pnl = 0.0
    through = None
    for a in sug.actions:
        bars = bars_of[a.ticker]
        ref, end = a.reference_price, bars[-1].close
        through = max(through, bars[-1].date) if through else bars[-1].date
        ret = (end / ref - 1) * 100 if ref else None
        path = walk(bars, a.stop_price, a.target_price) if a.stop_price or a.target_price else None
        hist = a.history
        d = a.debate
        fin = d.final_prediction if d else None
        plain = d.plain_prediction if d else None
        net = None
        if a.action == "BUY" and path is not None:
            net = path.gross_return_pct - side_pct("buy", path.entry_price, settings) - side_pct("sell", path.exit_price, settings)
        pick = {"ticker": a.ticker, "action": a.action, "quantity": a.quantity, "reference_price": ref, "end_date": str(bars[-1].date), "end_close": end,
                "return_pct": round(ret, 4) if ret is not None else None,
                "in_history_range": (hist.p10_pct <= ret <= hist.p90_pct) if (hist and hist.p10_pct is not None and ret is not None) else None,
                "history_range": [hist.p10_pct, hist.p90_pct] if hist else None,
                "in_final_range": (fin.range_low_pct <= ret <= fin.range_high_pct) if (fin and ret is not None) else None,
                "final_range": [fin.range_low_pct, fin.range_high_pct] if fin else None,
                "first_hit": ("target" if path.reached_target else "stop" if path.stopped else "neither") if path else None,
                "exit_reason": path.exit_reason if path else None, "exit_date": str(path.exit_date) if path else None,
                "exit_price": path.exit_price if path else None, "net_return_pct_if_bought": round(net, 4) if net is not None else None,
                "plain_direction": _dir(plain), "plain_result": direction_result(plain, ret) if ret is not None else None,
                "final_direction": _dir(fin), "final_result": direction_result(fin, ret) if ret is not None else None,
                "retried_direction": d.retried_direction if d else None, "contested": d.contested if d else None, "run_id": d.run_id if d else None}
        picks.append(pick)
        after = a.held_quantity - (a.quantity if a.action in ("SELL", "TRIM") else 0) + (a.quantity if a.action == "BUY" else 0)
        if after > 0 and ref:
            pnl += after * (end - ref)
            if a.action == "BUY":
                pnl -= after * end * side_pct("sell", end, settings) / 100
        if a.fees is not None:
            pnl -= a.fees.total_pkr
    port_ret = pnl / sug.equity_pkr * 100 if sug.equity_pkr else None
    ps = sug.portfolio
    outcome = {"suggestion_id": sug.suggestion_id, "as_of": str(sug.as_of), "horizon_days": h, "resolved_through": str(through), "snapshot": market.name,
               "resolved_at": datetime.now(timezone.utc).isoformat(), "picks": picks,
               "portfolio": {"pnl_pkr": round(pnl, 2), "return_pct": round(port_ret, 4) if port_ret is not None else None,
                             "simulated_range": [ps.p10_pct, ps.p90_pct] if ps.available else None,
                             "in_simulated_range": (ps.p10_pct <= port_ret <= ps.p90_pct) if (ps.available and port_ret is not None) else None,
                             "reached_target": (port_ret >= sug.profile.target_return_pct) if port_ret is not None else None,
                             "rule": "positions after the actions held to the h-th close at the reference prices, today's fees and the new buys' selling fees included, "
                                     "on equity"},
               "note": "what happened, recorded after the fact; one outcome is not evidence of accuracy (rule 10)"}
    if repo is not None:
        repo.set_outcome(sug.suggestion_id, outcome)
    if debate_repo is not None:
        for p in picks:
            if p["run_id"]:
                debate_repo.set_outcome(p["run_id"], {"source": "outcome tracker", "suggestion_id": sug.suggestion_id, "as_of": str(sug.as_of),
                                                      "horizon_days": h, "end_date": p["end_date"], "reference_close": p["reference_price"],
                                                      "end_close": p["end_close"], "return_pct": p["return_pct"],
                                                      "plain_direction": p["plain_direction"], "plain_result": p["plain_result"],
                                                      "retried_direction": p["retried_direction"], "final_direction": p["final_direction"],
                                                      "final_result": p["final_result"], "in_final_range": p["in_final_range"], "snapshot": market.name})
    return outcome


def summary(suggestions: list[PortfolioSuggestion]) -> dict:
    """Counts over the suggestions that have an outcome. Counts only, with the sample size; no accuracy claim."""
    done = [s for s in suggestions if s.outcome]
    picks = [p for s in done for p in s.outcome["picks"]]

    def tally(key: str) -> dict:
        out = {"right": 0, "wrong": 0, "no call": 0}
        for p in picks:
            if p.get(key) in out:
                out[p[key]] += 1
        return out

    in_hist = [p["in_history_range"] for p in picks if p.get("in_history_range") is not None]
    in_port = [s.outcome["portfolio"]["in_simulated_range"] for s in done if s.outcome["portfolio"].get("in_simulated_range") is not None]
    return {"suggestions": len(suggestions), "resolved": len(done), "picks": len(picks),
            "by_action": {k: sum(p["action"] == k for p in picks) for k in ("BUY", "SELL", "TRIM", "HOLD", "NO ACTION")},
            "plain_direction": tally("plain_result"), "final_direction": tally("final_result"),
            "inside_history_range": {"yes": sum(in_hist), "of": len(in_hist)}, "portfolio_inside_simulated_range": {"yes": sum(in_port), "of": len(in_port)},
            "note": f"counts over {len(done)} resolved suggestion(s) and {len(picks)} pick(s); a sample this small says nothing about accuracy"}
