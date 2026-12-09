"""The checked explanation of the Q3 portfolio advice (advisor build plan B5b, docs/advisor/advisor-portfolio.md, D52).

The same method as the starter's and the stock's (app/advisor/explain.py): code builds a FACTS sheet from the finished PortfolioPlan, one short
model call may use only its numbers, dates and ids, code checks the reply (`explain.check`), and a template built from the same sheet is the
fallback. Nothing here builds or changes a number of the advice. All model calls go through app/llm (CLAUDE.md rule 4).
"""

from __future__ import annotations

from app.advisor.explain import Explanation, _f, explain_lines
from app.advisor.portfolio_schemas import Candidate, PortfolioPlan
from app.advisor.starter_schemas import HORIZON_TEXT, SOME_PICKS_WILL_LOSE
from app.llm.base import LLM


def _trades(c: Candidate) -> str:
    if not c.trades:
        return "no trade"
    return "; ".join(f"{t.side} {t.shares} shares of {t.ticker} at PKR {_f(t.price_pkr)} (value PKR {_f(t.value_pkr)}, fees PKR {_f(t.fees.total_pkr)})"
                     for t in c.trades)


def _risk(c: Candidate) -> str:
    if c.risk is None:
        return c.risk_note or "risk not measured"
    r = c.risk
    return f"afterwards volatility {_f(r.volatility_pct)} % a year and worst drawdown {_f(r.worst_drawdown_1y_pct)} % ({r.band.get('text', '')})"


def _outcome(c: Candidate) -> str:
    if c.outcomes is None:
        return "no range of outcomes"
    x = c.outcomes
    return (f"over {x.days_simulated} trading days 80 % of resampled outcomes were between {_f(x.p10_pct)} % and {_f(x.p90_pct)} %, average "
            f"{_f(x.mean_pct)} %, a loss in {_f(100 * x.share_loss, 1)} % of draws; fees included; not a forecast")


def portfolio_facts(plan: PortfolioPlan) -> list[str]:
    """The lines the model may use, each number formatted as the advice shows it."""
    d = plan.as_of.isoformat()
    g = plan.diagnosis
    out = [f"REVIEW: {g.holdings_count} holdings as of {d}; equity PKR {_f(plan.equity_pkr)} (cash PKR {_f(plan.cash_pkr)}, new cash PKR "
           f"{_f(plan.new_cash_pkr)}); risk level {plan.risk_level}, goal {plan.goal}, horizon {HORIZON_TEXT.get(plan.horizon, plan.horizon)}; "
           f"{plan.review} review; prices are the last closes on or before {d} from {plan.price_source}; status {plan.status}."]
    if g.risk is not None:
        out.append(f"PORTFOLIO NOW: volatility {_f(g.risk.volatility_pct)} % a year and worst drawdown {_f(g.risk.worst_drawdown_1y_pct)} % "
                   f"({g.risk.band.get('text', '')}); {len(g.breaches)} rule breach(es).")
    else:
        out.append(f"PORTFOLIO NOW: {g.risk_note}; {len(g.breaches)} rule breach(es).")
    for h in plan.holdings:
        if not h.needs_attention:
            continue
        deb = (f"; debate run {h.debate.run_id}, direction {h.debate.direction}" if h.debate is not None and h.debate.run_id else "")
        out.append(f"ATTENTION {h.ticker}: {_f(100 * h.weight)} % of equity; " + "; ".join(f.text for f in h.flags if f.attention)
                   + (f"; scorecard {h.scorecard_id}" if h.scorecard_id else "") + f"{deb}.")
    out.append(f"NO ATTENTION NEEDED: {g.ok_count} holding(s), checked by code.")
    for c in plan.candidates:
        tag = " RECOMMENDED" if c.recommended else (f" NOT RECOMMENDED ({c.not_recommended_reason})" if c.not_recommended_reason else "")
        pend = ("; not yet fully checked: " + ", ".join(f"{p.ticker} PKR {_f(p.value_pkr)}" for p in c.pending_trades)) if c.pending_trades else ""
        out.append(f"CANDIDATE {c.kind}{tag} ({c.title}): {_trades(c)}; total fees PKR {_f(c.fees_pkr)}; turnover {_f(c.turnover_pct)} % of equity "
                   f"(limit {_f(c.turnover_limit_pct)} %); cash after PKR {_f(c.cash_after_pkr)}; {_risk(c)}; {_outcome(c)}{pend}"
                   + (f"; scorecards {', '.join(c.scorecard_ids)}" if c.scorecard_ids else "")
                   + (f"; debate runs {', '.join(c.debate_ids)}" if c.debate_ids else "") + ".")
    out.append(f"RECOMMENDATION: {plan.recommendation_reason}")
    if plan.to_debate:
        out.append("NOT YET FULLY CHECKED: " + ", ".join(f"{t} (largest trade PKR {_f(plan.trade_sizes[t])})" for t in plan.to_debate) + ".")
    if plan.counterfactual is not None:
        out.append(f"COUNTERFACTUAL: {plan.counterfactual.note}")
    out.append(f"ALWAYS SAY: {SOME_PICKS_WILL_LOSE}")
    return out


def portfolio_template(plan: PortfolioPlan) -> tuple[str, list[str]]:
    """A plain explanation from the advice's own numbers (the fallback); every number formatted as on the facts sheet."""
    g = plan.diagnosis
    att = [h.ticker for h in plan.holdings if h.needs_attention]
    parts = [f"Review of {g.holdings_count} holdings as of {plan.as_of.isoformat()}: "
             + (f"{', '.join(att)} need attention." if att else "no holding needs attention.")]
    rec = next((c for c in plan.candidates if c.recommended), None)
    if rec is not None:
        parts.append(f"The rules recommend: {rec.title.lower()} ({_trades(rec)}). Fees are PKR {_f(rec.fees_pkr)} and turnover {_f(rec.turnover_pct)} % "
                     f"of equity; {_risk(rec)}; {_outcome(rec)}.")
    else:
        parts.append("No candidate portfolio is recommended: every one is above your risk band or its risk cannot be measured.")
    others = [c.kind for c in plan.candidates if not c.recommended]
    if others:
        parts.append(f"Also shown: {', '.join(others)}.")
    if plan.to_debate:
        parts.append(f"Not yet fully checked, so left out: {', '.join(plan.to_debate)}.")
    if plan.counterfactual is not None:
        parts.append("The recommendation depends on the holdings' debates." if plan.counterfactual.depends_on_debate else
                     "The recommendation is the same without the holdings' debates: the rules on prices decided it.")
    parts.append(SOME_PICKS_WILL_LOSE)
    ids = [h.scorecard_id for h in plan.holdings if h.needs_attention and h.scorecard_id]
    if rec is not None:
        ids += rec.scorecard_ids
    return " ".join(parts), list(dict.fromkeys(ids))


PORTFOLIO_SYSTEM = """You explain a review of a Pakistan Stock Exchange portfolio that code has already built: three candidate portfolios and a ranking. You do not change them.
- Write plain English for a beginner, at most {max_words} words, in one short paragraph.
- Use ONLY the numbers, dates and ids in FACTS, written as they are there (you may round them). Never add another number, date or id.
- Say which holdings need attention and why, which candidate the rules recommend (or that none is) and its trades, fees, turnover, risk against
  the band, range of outcomes and chance of a loss. Mention that the other candidates are shown, and any trade not yet fully checked.
- Say whether the recommendation depends on the holdings' debates (COUNTERFACTUAL).
- Put every scorecard id and debate run id you rely on in cited_ids.
- No advice beyond the candidates, no forecast, no promise, and nothing like "guaranteed", "safe" or "risk-free". Say that some picks will lose money.
This is decision support and paper trading, not financial advice."""


def explain_portfolio(plan: PortfolioPlan, llm: LLM | None, max_words: int = 120, no_model_reason: str = "") -> Explanation:
    t_text, t_ids = portfolio_template(plan)
    return explain_lines(portfolio_facts(plan), t_text, t_ids, llm, PORTFOLIO_SYSTEM, max_words, no_model_reason, "review")
