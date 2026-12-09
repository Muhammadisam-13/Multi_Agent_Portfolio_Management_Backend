"""The checked explanation of the Q2 stock advice (advisor build plan B4b, docs/advisor/advisor-stock.md, D50).

The same method as the starter's (app/advisor/explain.py, B3b): code builds a FACTS sheet from the finished StockPlan, one short model call may
use only its numbers, dates and ids, code checks the reply (`explain.check`), and a template built from the same sheet is the fallback. Nothing here
builds or changes a number of the advice. All model calls go through app/llm (CLAUDE.md rule 4).
"""

from __future__ import annotations

from app.advisor.explain import Explanation, _f, explain_lines
from app.advisor.starter_schemas import HORIZON_TEXT, SOME_PICKS_WILL_LOSE
from app.advisor.stock_schemas import ROW_TEXT, Option, StockPlan
from app.llm.base import LLM


def _trades(o: Option) -> str:
    if not o.trades:
        return "no trade"
    return "; ".join(f"{t.side} {t.shares} shares of {t.ticker} at PKR {_f(t.price_pkr)} (value PKR {_f(t.value_pkr)}, fees PKR {_f(t.fees.total_pkr)})"
                     for t in o.trades)


def _risk(o: Option) -> str:
    if o.risk is None:
        return o.risk_note or "risk not measured"
    r = o.risk
    return (f"afterwards volatility {_f(r.volatility_pct)} % a year and worst drawdown {_f(r.worst_drawdown_1y_pct)} % "
            f"({r.band.get('text', '')})")


def _outcome(o: Option) -> str:
    if o.outcomes is None:
        return "no range of outcomes"
    x = o.outcomes
    return (f"over {x.days_simulated} trading days 80 % of resampled outcomes were between {_f(x.p10_pct)} % and {_f(x.p90_pct)} %, average "
            f"{_f(x.mean_pct)} %, a loss in {_f(100 * x.share_loss, 1)} % of draws; fees included; not a forecast")


def stock_facts(plan: StockPlan) -> list[str]:
    """The lines the model may use, each number formatted as the advice shows it."""
    d = plan.as_of.isoformat()
    p = plan.position
    out = [f"QUESTION: {plan.ticker} ({p.name}) as of {d}; equity PKR {_f(plan.equity_pkr)} (cash PKR {_f(plan.cash_pkr)}, new cash PKR "
           f"{_f(plan.new_cash_pkr)}); risk level {plan.risk_level}, goal {plan.goal}, horizon {HORIZON_TEXT.get(plan.horizon, plan.horizon)}; prices "
           f"are the last closes on or before {d} from {plan.price_source}; status {plan.status}."]
    if p.held:
        out.append(f"POSITION: {p.lots} lots of {p.ticker}, PKR {_f(p.value_pkr)} = {_f(100 * p.weight)} % of equity (cap {_f(100 * p.cap)} %), "
                   f"price PKR {_f(p.price_pkr)} on {p.price_date.isoformat()}"
                   + (f", {_f(p.unrealised_pct)} % against the average cost" if p.unrealised_pct is not None else "")
                   + (f"; fit score {p.fit_score:.1f} (scorecard {p.scorecard_id}; a fit score, not a forecast)" if p.scorecard_id else "")
                   + f"; evidence {p.evidence_depth.replace('_', ' ')}.")
    else:
        out.append(f"POSITION: you do not hold {p.ticker}; price PKR {_f(p.price_pkr)} on {p.price_date.isoformat()}"
                   + (f"; fit score {p.fit_score:.1f} (scorecard {p.scorecard_id})" if p.scorecard_id else "") + ".")
    for b in p.breaches:
        out.append(f"RULE BREACH: {b}.")
    v = plan.debate.view
    if v is not None and v.run_id:
        conf = f"{v.confidence:.2f}" if v.confidence is not None else "unknown"
        comp = f"{v.composite:.2f}" if v.composite is not None else "none"
        out.append(f"DEBATE of {plan.ticker}: run {v.run_id}, final direction {v.direction}, confidence {conf}, faithfulness composite {comp}; "
                   f"{ROW_TEXT[plan.debate.row]}.")
    else:
        out.append(f"DEBATE of {plan.ticker}: none ({plan.debate.reason}); {ROW_TEXT[plan.debate.row]}.")
    for c in plan.candidates:
        if c.status in ("offered", "rejected"):
            out.append(f"CANDIDATE {c.ticker} {c.status}: fit score {c.fit_score:.1f} (scorecard {c.scorecard_id}); debate run {c.debate.run_id}; "
                       f"{c.reason}.")
        elif c.status == "not_debated_yet":
            out.append(f"CANDIDATE {c.ticker}: not yet debated, so not offered.")
    for o in plan.options:
        if not o.available:
            out.append(f"OPTION {o.kind}: not available ({o.not_available_reason}).")
            continue
        tag = " RECOMMENDED" if o.recommended else (" ABOVE YOUR RISK BAND" if o.band_label == "above" else "")
        wait = f"; waiting for the debate of {', '.join(o.waiting_for)}" if o.waiting_for else ""
        stop = f"; stop at PKR {_f(o.stop.stop_price_pkr)}" if o.stop else ""
        out.append(f"OPTION {o.kind}{tag} ({o.title}): {_trades(o)}; total fees PKR {_f(o.fees_pkr)}; cash after PKR {_f(o.cash_after_pkr)}; "
                   f"{plan.ticker} {_f(100 * o.weights_after.get(plan.ticker, 0.0))} % of equity after{stop}; {_risk(o)}; {_outcome(o)}{wait}.")
    out.append(f"RECOMMENDATION: {plan.recommendation_reason}")
    if plan.counterfactual is not None:
        out.append(f"COUNTERFACTUAL: {plan.counterfactual.note}")
    out.append(f"ALWAYS SAY: {SOME_PICKS_WILL_LOSE}")
    return out


def stock_template(plan: StockPlan) -> tuple[str, list[str]]:
    """A plain explanation from the advice's own numbers (the fallback); every number formatted as on the facts sheet."""
    parts = [f"{plan.ticker} as of {plan.as_of.isoformat()}: {ROW_TEXT[plan.debate.row]}."]
    rec = next((o for o in plan.options if o.recommended), None)
    if rec is not None:
        parts.append(f"The rules recommend: {rec.title.lower()} ({_trades(rec)}). Fees are PKR {_f(rec.fees_pkr)}; {_risk(rec)}; {_outcome(rec)}.")
    else:
        parts.append("No option is recommended: every option you can take now is waiting for a debate or is above your risk band.")
    others = [o.title.lower() for o in plan.options if o.available and not o.recommended]
    if others:
        parts.append(f"Other options shown: {'; '.join(others)}.")
    waiting = sorted({t for o in plan.options for t in o.waiting_for})
    if waiting:
        parts.append(f"Waiting for the debate of {', '.join(waiting)}.")
    if plan.counterfactual is not None:
        parts.append("The recommendation depends on the debate." if plan.counterfactual.depends_on_debate else
                     "The recommendation is the same without the debate: the rules on prices decided it.")
    parts.append(SOME_PICKS_WILL_LOSE)
    cited = [i for i in ([plan.position.scorecard_id] + [x for o in plan.options if o.recommended for x in o.scorecard_ids]) if i]
    return " ".join(parts), list(dict.fromkeys(cited))


STOCK_SYSTEM = """You explain options for one stock in a Pakistan Stock Exchange portfolio that code has already built and ranked. You do not change them.
- Write plain English for a beginner, at most {max_words} words, in one short paragraph.
- Use ONLY the numbers, dates and ids in FACTS, written as they are there (you may round them). Never add another number, date or id.
- Say what the debate found, which option the rules recommend (or that none is) and why, its fees, its risk against the band, its range of
  outcomes and its chance of a loss. Mention that other options are shown, and any option waiting for a debate.
- Say whether the recommendation depends on the debate (COUNTERFACTUAL).
- Put every scorecard id and debate run id you rely on in cited_ids.
- No advice beyond the options, no forecast, no promise, and nothing like "guaranteed", "safe" or "risk-free". Say that some picks will lose money.
This is decision support and paper trading, not financial advice."""


def explain_stock(plan: StockPlan, llm: LLM | None, max_words: int = 120, no_model_reason: str = "") -> Explanation:
    t_text, t_ids = stock_template(plan)
    return explain_lines(stock_facts(plan), t_text, t_ids, llm, STOCK_SYSTEM, max_words, no_model_reason, "advice")
