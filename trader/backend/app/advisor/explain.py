"""The checked explanation of a starter plan (advisor build plan B3b, docs/advisor/advisor-starter-api.md, D49).

One short model call writes a plain-language explanation from a FACTS sheet that code builds from the finished plan. The model may use only the
numbers, dates and ids of that sheet. Code then checks the reply:
  * every id it cites or writes (scorecard ids `<T>-SCORE-<date>`, debate run ids) is on the sheet;
  * every date it writes is on the sheet;
  * every other number it writes equals a number on the sheet, at the precision the reply uses (15.85 may be written 15.9 or 16, never 17);
  * no guaranteed-profit or no-risk wording (`app/portfolio/wording.py`), and not longer than about ADVISOR_EXPLAIN_MAX_WORDS words.
If the call fails or any check fails, the explanation is a template built from the same sheet (so it passes the same check), and the reply says
which was used (`source`: model or template) and why.

All model calls go through app/llm (CLAUDE.md rule 4). Nothing here builds or changes a number of the plan.
"""

from __future__ import annotations

import re
import time
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, Field

from app.advisor.starter_schemas import HORIZON_TEXT, SOME_PICKS_WILL_LOSE, StarterPlan
from app.llm.base import LLM, LLMError
from app.portfolio.wording import banned_hits

SCORE_ID = re.compile(r"\b[A-Z][A-Z0-9]{0,11}-SCORE-\d{4}-\d{2}-\d{2}\b")
RUN_ID = re.compile(r"\b[0-9a-f]{32}\b")
ANY_ID = re.compile(r"\b[A-Z][A-Z0-9]{0,11}-[A-Z]{2,}(?:-[A-Z0-9]+)+\b")         # anything shaped like an evidence id (OGDC-ANN-2026-10-01-a1 ...)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])")


class ExplanationReply(BaseModel):
    """What the model returns."""
    text: str = Field(max_length=4000, description="the explanation, plain English, at most the word limit")
    cited_ids: list[str] = Field(default_factory=list, description="every scorecard id and debate run id the text relies on")


class ExplanationCheck(BaseModel):
    passed: bool
    problems: list[str] = Field(default_factory=list)
    numbers_checked: int = 0
    ids_checked: int = 0
    dates_checked: int = 0


class Explanation(BaseModel):
    text: str
    source: str                                  # "model" or "template"
    cited_ids: list[str]
    check: ExplanationCheck                      # the check of the text shown (a template is checked too)
    model_check: ExplanationCheck | None = None  # the check of the model's reply, when there was one (failed -> template)
    model_error: str | None = None               # why there is no model reply
    provider: str | None = None
    model: str | None = None
    latency_ms: float | None = None
    note: str


# --- the facts sheet ------------------------------------------------------------------------------------------------------------------------
def _f(x: float, d: int = 2) -> str:
    return f"{x:,.{d}f}"


def facts(plan: StarterPlan, debates: dict[str, dict] | None = None) -> list[str]:
    """The lines the model may use, each number formatted as the plan shows it. `debates`: ticker -> {"run_id", "direction", "composite"} for picks
    with a debate (the route passes them; the plan's picks also carry their views)."""
    d = plan.as_of.isoformat()
    out = [f"PLAN: PKR {_f(plan.amount_pkr)} at the {plan.risk_level} risk level, goal {plan.goal}, horizon {HORIZON_TEXT.get(plan.horizon, plan.horizon)}, "
           f"as of {d}; prices are the closes of {d} from {plan.price_source}; status {plan.status}; {len(plan.picks)} picks."]
    if plan.not_recommended_reason:
        out.append(f"NOT RECOMMENDED: {plan.not_recommended_reason}")
    if plan.band_swap:
        out.append(f"BAND SWAP: {plan.band_swap.reason}")
    if plan.vol_retry and plan.vol_retry.used:
        out.append(f"KEPT IN CASH FOR THE RISK BAND: PKR {_f(plan.cash.held_for_volatility_pkr)}.")
    for p in plan.picks:
        v = p.debate
        deb = (f"debate run {v.run_id}: final direction {v.direction}, faithfulness composite {v.composite:.2f}" if v is not None and v.run_id
               and v.composite is not None else "not yet debated")
        out.append(f"PICK {p.ticker} ({p.name}): {p.lots} lots, {_f(100 * p.weight)} % of the amount, cost PKR {_f(p.cost_pkr)} including fees "
                   f"PKR {_f(p.fees.total_pkr)}; price PKR {_f(p.price_pkr)} on {p.price_date.isoformat()}; fit score {p.overall_score:.1f} "
                   f"(scorecard {p.why.scorecard_id}; a fit score, not a forecast); evidence {p.evidence_depth.replace('_', ' ')}; {deb}.")
    for s in plan.swaps:
        out.append(f"SWAPPED OUT {s.ticker}: {s.reason}" + (f"; debate run {s.run_id}" if s.run_id else "") +
                   (f"; {s.replaced_by} took its place." if s.replaced_by else "; no candidate was left."))
    c = plan.cash
    out.append(f"CASH: PKR {_f(plan.cash_left_pkr)} left in cash (reserve PKR {_f(c.reserve_pkr)}); invested PKR {_f(plan.invested_pkr)}; "
               f"total fees PKR {_f(plan.total_fees_pkr)}.")
    if plan.risk:
        r = plan.risk
        b = r.band.get("band", {})
        out.append(f"RISK: volatility {_f(r.volatility_pct)} % a year and worst drawdown {_f(r.worst_drawdown_1y_pct)} % over {r.days} trading days "
                   f"from {r.first_date.isoformat()} to {r.last_date.isoformat()}; {r.band.get('text', '')} (band {_f(b.get('vol_low', 0))} to "
                   f"{_f(b.get('vol_high', 0))} % volatility, worst drawdown up to {_f(b.get('drawdown_high', 0))} %).")
    if plan.outcomes:
        o = plan.outcomes
        out.append(f"OUTCOMES: over {o.days_simulated} trading days, 80 % of resampled outcomes were between {_f(o.p10_pct)} % and {_f(o.p90_pct)} %, "
                   f"average {_f(o.mean_pct)} %, median {_f(o.median_pct)} %; a loss in {_f(100 * o.share_loss, 1)} % of draws; fees included; "
                   f"history from {o.first_date.isoformat() if o.first_date else d} to {o.last_date.isoformat() if o.last_date else d}; not a forecast.")
    out.append(f"ALWAYS SAY: {SOME_PICKS_WILL_LOSE}")
    return out


def allowed(lines: list[str]) -> tuple[set[str], set[str], list[Decimal]]:
    """(ids, dates, numbers) that appear on the sheet."""
    text = "\n".join(lines)
    ids = set(SCORE_ID.findall(text)) | set(RUN_ID.findall(text))
    dates = set(DATE.findall(text))
    rest = DATE.sub(" ", RUN_ID.sub(" ", SCORE_ID.sub(" ", text)))
    nums = [_dec(m) for m in NUMBER.findall(rest)]
    return ids, dates, [n for n in nums if n is not None]


def _dec(s: str) -> Decimal | None:
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None


def _matches(n: Decimal, written: str, pool: list[Decimal]) -> bool:
    """`n` (as written in the reply) is a sheet number rounded to the reply's own precision."""
    places = len(written.split(".")[1]) if "." in written else 0
    tol = Decimal(5) / (Decimal(10) ** (places + 1)) + Decimal("1e-9")
    return any(abs(n - a) <= tol for a in pool)


def check(text: str, cited: list[str], lines: list[str], max_words: int) -> ExplanationCheck:
    ids, dates, pool = allowed(lines)
    problems: list[str] = []
    if not text.strip():
        problems.append("the text is empty")
    words = len(text.split())
    if words > max_words * 1.25:
        problems.append(f"{words} words, more than the limit of {max_words}")
    for pat, s in banned_hits(text):
        problems.append(f"banned wording ({pat}) in: {s[:80]}")
    bad_cited = [i for i in cited if i not in ids]
    if bad_cited:
        problems.append(f"cites id(s) not in the plan: {', '.join(bad_cited)}")
    found_ids = set(SCORE_ID.findall(text)) | set(RUN_ID.findall(text)) | set(ANY_ID.findall(text))
    bad_ids = sorted(i for i in found_ids if i not in ids)
    if bad_ids:
        problems.append(f"writes id(s) not in the plan: {', '.join(bad_ids)}")
    rest = ANY_ID.sub(" ", RUN_ID.sub(" ", SCORE_ID.sub(" ", text)))
    found_dates = DATE.findall(rest)
    bad_dates = sorted({x for x in found_dates if x not in dates})
    if bad_dates:
        problems.append(f"writes date(s) not in the plan: {', '.join(bad_dates)}")
    rest = DATE.sub(" ", rest)
    found_nums = NUMBER.findall(rest)
    bad_nums = []
    for w in found_nums:
        n = _dec(w)
        if n is None or not _matches(n, w.replace(",", ""), pool):
            bad_nums.append(w)
    if bad_nums:
        problems.append(f"writes number(s) not in the plan: {', '.join(sorted(set(bad_nums)))}")
    return ExplanationCheck(passed=not problems, problems=problems, numbers_checked=len(found_nums), ids_checked=len(found_ids) + len(cited),
                            dates_checked=len(found_dates))


# --- the template ----------------------------------------------------------------------------------------------------------------------------
def template(plan: StarterPlan) -> tuple[str, list[str]]:
    """A plain explanation from the plan's own numbers (the fallback). Every number in it is formatted as on the facts sheet."""
    d = plan.as_of.isoformat()
    parts: list[str] = []
    if plan.not_recommended_reason:
        parts.append(f"Not recommended: this plan is above the risk band of the {plan.risk_level} level.")
    if plan.band_swap:
        parts.append(f"Your {plan.band_swap.requested_level} plan was above its risk band, so the {plan.band_swap.shown_level} plan is shown.")
    if plan.picks:
        holdings = ", ".join(f"{p.ticker} {_f(100 * p.weight)} %" for p in plan.picks)
        parts.append(f"For PKR {_f(plan.amount_pkr)} at the {plan.risk_level} level (goal {plan.goal}), the plan holds {len(plan.picks)} stocks: "
                     f"{holdings}. PKR {_f(plan.cash_left_pkr)} stays in cash; fees are PKR {_f(plan.total_fees_pkr)}.")
    else:
        parts.append(f"No stock passed every rule on {d}, so the whole amount stays in cash.")
    if plan.risk:
        r = plan.risk
        parts.append(f"On the closes of {d}, its volatility was {_f(r.volatility_pct)} % a year and its worst drawdown {_f(r.worst_drawdown_1y_pct)} % "
                     f"({r.band.get('text', '').lower() or r.band.get('label', '')}).")
    if plan.outcomes:
        o = plan.outcomes
        parts.append(f"Over {o.days_simulated} trading days, 80 % of resampled outcomes were between {_f(o.p10_pct)} % and {_f(o.p90_pct)} % "
                     f"(average {_f(o.mean_pct)} %), fees included; {_f(100 * o.share_loss, 1)} % of them were losses. This resamples history; "
                     f"it is not a forecast.")
    debated = [p.ticker for p in plan.picks if p.status == "debated"]
    waiting = [p.ticker for p in plan.picks if p.status != "debated"]
    if debated:
        parts.append(f"Debated and checked: {', '.join(debated)}.")
    if waiting:
        parts.append(f"Not yet debated: {', '.join(waiting)}.")
    for s in plan.swaps:
        parts.append(f"{s.ticker} was swapped out ({s.reason})" + (f" for {s.replaced_by}." if s.replaced_by else "."))
    parts.append(SOME_PICKS_WILL_LOSE)
    cited = [p.why.scorecard_id for p in plan.picks]
    return " ".join(parts), cited


SYSTEM = """You explain a starter stock portfolio for the Pakistan Stock Exchange that code has already built. You do not change it.
- Write plain English for a beginner, at most {max_words} words, in one short paragraph.
- Use ONLY the numbers, dates and ids in FACTS, written as they are there (you may round them). Never add another number, date or id.
- Mention the picks and their weights, the cash left, the risk against the band, the range of outcomes and the chance of a loss.
- If FACTS has NOT RECOMMENDED or BAND SWAP, say that first. Name the picks that are not yet debated, and any swap with its reason.
- Put every scorecard id and debate run id you rely on in cited_ids.
- No advice beyond the plan, no forecast, no promise, and nothing like "guaranteed", "safe" or "risk-free". Say that some picks will lose money.
This is decision support and paper trading, not financial advice."""


def prompt(lines: list[str]) -> str:
    return "FACTS:\n" + "\n".join(f"- {x}" for x in lines)


def explain(plan: StarterPlan, llm: LLM | None, max_words: int = 120, no_model_reason: str = "") -> Explanation:
    """One model call (when `llm` is given), checked by code; the template otherwise or when the call or the check fails."""
    t_text, t_ids = template(plan)
    return explain_lines(facts(plan), t_text, t_ids, llm, SYSTEM, max_words, no_model_reason, "plan")


def explain_lines(lines: list[str], t_text: str, t_ids: list[str], llm: LLM | None, system: str, max_words: int = 120, no_model_reason: str = "",
                  what: str = "plan") -> Explanation:
    """The shared core (B3b starter, B4b stock advice): one model call on the FACTS lines, checked by code against them; the template (built from
    the same numbers, so it passes the same check) when there is no model, the call fails or the check fails."""
    t_check = check(t_text, t_ids, lines, max(max_words, len(t_text.split())))
    if llm is None:
        return Explanation(text=t_text, source="template", cited_ids=t_ids, check=t_check, model_error=no_model_reason or "no model is configured",
                           note=f"Template explanation built by code from the {what} (no model was asked).")
    started = time.perf_counter()
    try:
        res = llm.complete_json_with_meta(system.format(max_words=max_words), prompt(lines), ExplanationReply)
    except LLMError as exc:
        return Explanation(text=t_text, source="template", cited_ids=t_ids, check=t_check, model_error=f"the model call failed: {exc}",
                           provider=getattr(llm, "provider", None), model=getattr(llm, "model", None),
                           note=f"Template explanation built by code from the {what}: the model call failed.")
    latency = round((time.perf_counter() - started) * 1000, 1)
    reply = res.parsed
    m_check = check(reply.text, list(reply.cited_ids), lines, max_words)
    meta = dict(provider=res.meta.provider, model=res.meta.model, latency_ms=latency)
    if not m_check.passed:
        return Explanation(text=t_text, source="template", cited_ids=t_ids, check=t_check, model_check=m_check, **meta,
                           note=f"Template explanation built by code from the {what}: the model's text failed the check ("
                                + "; ".join(m_check.problems) + ").")
    return Explanation(text=reply.text.strip(), source="model", cited_ids=list(reply.cited_ids), check=m_check, model_check=m_check, **meta,
                       note=f"Written by the model from the {what}'s facts; every number, date and id in it was checked by code against the {what}.")
