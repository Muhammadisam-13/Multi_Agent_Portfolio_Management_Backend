"""The starter portfolio for a new user with cash and no stocks (advisor build plan B3a; rules: docs/advisor/advisor-starter.md; decision D47).

PURE code: no model call, no route, no debate (B3b adds the route, the debates and the explanation). Every number comes from prices dated on or
before as_of, through `AdvisorData` (B1) and its `ScoreBook` (B2, computed once per as_of; a change of risk level or goal recomputes nothing).

    build_starter(request, data, debate_views=None) -> StarterPlan        the plan at the request's level, plus a safer and a riskier variant

Rules, in order (each one is a rule id in the plan's trace; the ids are listed in starter_schemas.RULES):
1. Candidates: the scoring universe, minus the hard screens (avoid list, stale price, at the price limit, bonus / split break, minimum liquidity of the
   level, order too large for the daily traded value, fees too high for the price), then the goal's filter (D46), then `can_debate`: only
   debatable stocks can be picks; the others are listed as "scored by code, not debated".
2. Rank by the goal's fit score (beginners: ties at 0.1 broken by lower volatility, then higher liquidity). Walk down greedily: take a stock only if
   its daily-return correlation with every pick already taken is known and at most the level's max_correlation (last HISTORY_LOOKBACK_DAYS
   trading days to as_of), at most ADVISOR_STARTER_MAX_PER_GROUP picks per sector-proxy group, and one lot fits under the weight cap.
3. Number of stocks = min(level's max_stocks (ADVISOR_STARTER_MAX_STOCKS overrides risk.py for the starter, D48), floor(investable /
   ADVISOR_STARTER_MIN_POSITION_PKR)), at least 1.
4. Cash reserve and weight cap from app/portfolio/risk.py; minimum-variance weights (inverse volatility when the covariance is unstable); lots
   rounded down with fees; cash left shown and split into reserve, what the caps could not place, and lot rounding.
5. Beginners: tranche suggestion; a monthly top-up as extra tranches.
6. Debate views (optional, from the caller): a pick whose debate is down, contested, abstained or below the composite threshold is swapped for the
   next candidate; a pick with no view is "not yet debated" and the plan is not final. Call it again after the debates.
7. Output with the portfolio's risk vs the band, an 80 % bootstrap range over the horizon (fees included), the chance of a loss, the warnings and
   two variants (one level safer, one riskier; none beyond the ends). D49: a plan above its band (any level, any goal) is retried once with its
   weights scaled to aim inside the band (the rest stays in cash); still above, it is marked not recommended with a plain warning, and the plan one
   level safer is shown instead when it fits the requested band.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Mapping

import numpy as np
import pandas as pd

from app.advisor.data import AdvisorData
from app.advisor.riskband import band_for, band_label, limits_for_level, to_risk_level
from app.advisor.scorecard import Ranking, ScoreBook, rank
from app.advisor.starter_schemas import (HORIZON_TEXT, HORIZONS, RULES, BandSwap, CashBreakdown, DebateView, Exclusion, NotDebated, Outcomes, Pick, PortfolioRisk,
                                         Skip, StarterInputError, StarterPlan, StarterRequest, Swap, TraceEntry, Tranche, TrancheItem, VolRetry, Why)
from app.advisor.weights import ann_vol, inverse_vol, max_drawdown, min_variance, project_capped_simplex
from app.core.config import Settings
from app.portfolio.fees import NOT_MODELLED_TAX, fees, round_trip_pct, side_pct
from app.portfolio.market import AsOfView, TickerState
from app.portfolio.risk import LEVELS, RiskParams
from app.portfolio.simulate import simulate
from app.portfolio.sizing import round_down_to_lot

LEVEL_ORDER: tuple[str, ...] = tuple(LEVELS)            # conservative, moderate, aggressive (safest first)
SCREEN_RULES = ("R1_AVOID", "R1_STALE", "R1_LIMIT", "R1_BREAK", "R1_LIQUIDITY", "R1_ORDER_SIZE", "R1_FEES")
SETTINGS_PREFIXES = ("advisor_", "fee_", "lot_", "sim_", "history_", "liquidity_", "scoring_", "price_limit", "jump_", "adjust_")
TIE_DECIMALS = 1                                         # fit scores are shown with one decimal; equal at that precision = a tie (rule 5)


def validate_horizon_days(v: Mapping[str, int]) -> dict[str, int]:
    """ADVISOR_STARTER_HORIZON_DAYS: exactly the three horizons, each 1 to 750 trading days (the code also caps it at the history it has)."""
    if set(v) != set(HORIZONS):
        raise ValueError(f"ADVISOR_STARTER_HORIZON_DAYS needs exactly {', '.join(HORIZONS)}; got {', '.join(sorted(v))}")
    out = {}
    for k, x in v.items():
        if int(x) != x or not 1 <= int(x) <= 750:
            raise ValueError(f"ADVISOR_STARTER_HORIZON_DAYS[{k}] must be a whole number of trading days from 1 to 750, got {x!r}")
        out[k] = int(x)
    return out


WEIGHT_METHODS = {"blend": "blend of minimum variance and score-tilted weights", "min_variance": "minimum variance",
                  "inverse_vol": "inverse volatility"}


def validate_weight_methods(v: Mapping[str, str]) -> dict[str, str]:
    """ADVISOR_STARTER_WEIGHTS (D48): exactly the three risk levels, each blend, min_variance or inverse_vol."""
    if set(v) != set(LEVEL_ORDER):
        raise ValueError(f"ADVISOR_STARTER_WEIGHTS needs exactly {', '.join(LEVEL_ORDER)}; got {', '.join(sorted(v))}")
    bad = {k: x for k, x in v.items() if x not in WEIGHT_METHODS}
    if bad:
        raise ValueError(f"ADVISOR_STARTER_WEIGHTS: unknown method(s) {bad}; use {' or '.join(WEIGHT_METHODS)}")
    return dict(v)


def validate_mv_share(v: Mapping[str, float]) -> dict[str, float]:
    """ADVISOR_STARTER_MV_SHARE (D48): exactly the three risk levels, each a share of minimum variance from 0 to 1."""
    if set(v) != set(LEVEL_ORDER):
        raise ValueError(f"ADVISOR_STARTER_MV_SHARE needs exactly {', '.join(LEVEL_ORDER)}; got {', '.join(sorted(v))}")
    for k, x in v.items():
        if not 0 <= float(x) <= 1:
            raise ValueError(f"ADVISOR_STARTER_MV_SHARE[{k}] must be from 0 to 1, got {x!r}")
    return {k: float(x) for k, x in v.items()}


def validate_max_stocks(v: Mapping[str, int]) -> dict[str, int]:
    """ADVISOR_STARTER_MAX_STOCKS (D48 P3): a subset of the risk levels, each a whole number of stocks from 1 to 30."""
    unknown = set(v) - set(LEVEL_ORDER)
    if unknown:
        raise ValueError(f"ADVISOR_STARTER_MAX_STOCKS: unknown level(s) {', '.join(sorted(unknown))}; use {', '.join(LEVEL_ORDER)}")
    for k, x in v.items():
        if int(x) != x or not 1 <= int(x) <= 30:
            raise ValueError(f"ADVISOR_STARTER_MAX_STOCKS[{k}] must be a whole number from 1 to 30, got {x!r}")
    return {k: int(x) for k, x in v.items()}


def _paisa(x: float) -> int:
    return int(round(x * 100))


def _pkr(p: int) -> float:
    return p / 100


def _r(x: float, d: int = 4) -> float:
    return round(float(x) + 0.0, d)


def plan_id(req: StarterRequest, level: str, views: Mapping[str, DebateView], price_source: str, s: Settings, vol_scale: float = 1.0) -> str:
    """sha256 of everything the plan depends on: the request, the level, the debate views, the price source and the settings the rules read
    (and the D49 volatility scale of a retried plan)."""
    cfg = {k: v for k, v in s.model_dump(mode="json").items() if k.startswith(SETTINGS_PREFIXES)}
    body = {"request": req.model_dump(mode="json"), "level": level, "price_source": price_source, "settings": cfg,
            "views": {t: views[t].model_dump(mode="json") for t in sorted(views)}}
    if vol_scale < 1:
        body["vol_scale"] = round(vol_scale, 12)
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()


def debate_problem(v: DebateView, threshold: float) -> str | None:
    """Why a debate view makes a stock unfit as a pick (rule 6), or None when it passes."""
    bits = []
    if v.direction == "down":
        bits.append("the debate's final direction is down")
    if v.contested:
        bits.append("the debate is contested")
    if v.abstained:
        bits.append("the debate abstained")
    if v.composite is None:
        bits.append("the debate has no faithfulness composite (counted as below the threshold)")
    elif v.composite < threshold:
        bits.append(f"faithfulness composite {v.composite:.2f} is below {threshold:g}")
    return "; ".join(bits) or None


@dataclass
class _Cand:
    ticker: str
    rank: int
    overall: float
    vol_250: float | None
    median_value_20: float | None
    price: float
    group: str | None


class _Planner:
    """One plan at one risk level. Holds nothing between calls; the ScoreBook is shared (AdvisorData caches it per as_of)."""

    def __init__(self, req: StarterRequest, level: str, data: AdvisorData, views: Mapping[str, DebateView], s: Settings, book: ScoreBook,
                 view: AsOfView, vol_scale: float = 1.0):
        self.req, self.level, self.data, self.views, self.s, self.book, self.view = req, level, data, views, s, book, view
        self.vol_scale = float(vol_scale)            # D49: < 1 on the volatility retry: every weight is scaled by it, the rest stays in cash
        self.retry_problem: str | None = None        # D49: why the scaled weights are not usable (a pick under the minimum position)
        self.risk: RiskParams = limits_for_level(level, req.goal)
        # the starter's own stock count (D48 P3): ADVISOR_STARTER_MAX_STOCKS overrides risk.py's max_stocks for this level when set
        self.max_stocks = s.advisor_starter_max_stocks.get(level, self.risk.max_stocks)
        self.max_stocks_note = (f" (ADVISOR_STARTER_MAX_STOCKS; app/portfolio/risk.py has {self.risk.max_stocks})"
                                if self.max_stocks != self.risk.max_stocks else "")
        self.L = s.history_lookback_days
        self.amount = float(req.amount_pkr)
        self.trace: list[TraceEntry] = []
        self.notes: list[str] = []
        self._corr: dict[tuple[str, str], float | None] = {}
        self.d = req.as_of.isoformat()

    def t(self, rule: str, text: str, tickers: list[str] | None = None) -> None:
        self.trace.append(TraceEntry(rule=rule, text=text, tickers=tickers or []))

    # --- rule 1 --------------------------------------------------------------------------------------------------------------------------
    def screens(self, ticker: str, st: TickerState) -> list[tuple[str, str]]:
        s, risk, out = self.s, self.risk, []
        if ticker in self.req.avoid:
            out.append(("R1_AVOID", "on your avoid list"))
        if not st.fresh:
            out.append(("R1_STALE", f"no price on {self.d}" + (f" (last price {st.last_date})" if st.last_date else "")))
            return out                                    # the other screens need a price on as_of
        if st.limit_proximity not in (0.0, None):
            side = "upper" if st.limit_proximity > 0 else "lower"
            out.append(("R1_LIMIT", f"closed within {s.price_limit_near_fraction:.0%} of its {st.limit_pct:g} % daily {side} price limit on {self.d}"))
        if st.breaks_in_window:
            out.append(("R1_BREAK", f"a suspected bonus / split break in the last {self.L} trading days: {st.breaks_in_window[-1]}"))
        mv = st.median_value_20
        intended = self.intended_order()
        if mv is None or mv < risk.min_liquidity_pkr:
            out.append(("R1_LIQUIDITY", f"20-day median traded value {'unknown' if mv is None else f'PKR {mv:,.0f}'} to {self.d} is below the "
                                        f"{risk.level} minimum of PKR {risk.min_liquidity_pkr:,.0f}"))
        elif s.liquidity_max_share * mv < intended:
            out.append(("R1_ORDER_SIZE", f"an order of up to PKR {intended:,.0f} would be more than {s.liquidity_max_share:.0%} of the 20-day median "
                                         f"traded value (PKR {mv:,.0f} to {self.d})"))
        rt = round_trip_pct(st.close, s)
        if rt > s.advisor_starter_max_fee_share_pct:
            out.append(("R1_FEES", f"round-trip fees about {rt:.2f} % of the value at PKR {st.close:,.2f} (the per-share minimum commission), above "
                                   f"{s.advisor_starter_max_fee_share_pct:g} %"))
        return out

    def intended_order(self) -> float:
        """The largest order one pick can need: the weight cap of the amount, or the investable amount if smaller (as the builder screens)."""
        return min(self.risk.max_weight * self.amount, self.amount * (1 - self.risk.cash_reserve))

    def candidates(self, ranking: Ranking) -> tuple[list[_Cand], list[Exclusion], list[NotDebated], int]:
        exclusions: list[Exclusion] = []
        for t in sorted(self.book.excluded):
            exclusions.append(Exclusion(ticker=t, rule="R1_UNIVERSE", rules=["R1_UNIVERSE"], reason=self.book.excluded[t]))
        cands, not_deb = [], []
        n_goal = 0
        for e in ranking.entries:
            st = self.view.state(e.ticker, self.L)
            hits = self.screens(e.ticker, st)
            if hits:
                exclusions.append(Exclusion(ticker=e.ticker, rule=hits[0][0], rules=[h[0] for h in hits], reason="; ".join(h[1] for h in hits)))
                continue
            if not e.passed or e.overall is None:
                n_goal += 1
                reason = e.reason if not e.passed else f"no family weighted by the goal {self.req.goal} is scored for {e.ticker}"
                exclusions.append(Exclusion(ticker=e.ticker, rule="R1_GOAL_FILTER", rules=["R1_GOAL_FILTER"], reason=reason))
                continue
            m = self.book.metrics[e.ticker].values
            c = _Cand(e.ticker, 0, float(e.overall), m.get("vol_250"), st.median_value_20, float(st.close), self.book.proxy.groups.get(e.ticker))
            if self.data.can_debate(e.ticker):
                cands.append(c)
            else:
                not_deb.append(c)
        if self.req.avoid:
            unknown = [t for t in self.req.avoid if t not in self.book.metrics and t not in self.book.excluded]
            if unknown:
                self.notes.append(f"Avoid list: {', '.join(unknown)} not in the data on {self.d}; nothing to remove.")
        self.t("R1_UNIVERSE", f"{len(self.book.universe)} stocks in the scoring universe on {self.d} ({self.book.source}); {len(self.book.excluded)} "
                              f"not scored (too little history), never picked.", sorted(self.book.excluded))
        for rule in SCREEN_RULES:
            hit = [x.ticker for x in exclusions if rule in x.rules]
            self.t(rule, f"{RULES[rule]}: {len(hit)} stock(s) on {self.d}; see exclusions.", hit)
        skipped = f"; filters that could not run: {'; '.join(ranking.skipped_filters)}" if ranking.skipped_filters else ""
        self.t("R1_GOAL_FILTER", f"goal {self.req.goal} at {self.level}: {n_goal} stocks removed by the goal's filter{skipped}.",
               [x.ticker for x in exclusions if x.rule == "R1_GOAL_FILTER"])
        self.t("R1_DEBATABLE", f"{len(cands)} debatable candidates left; {len(not_deb)} other stocks passed but cannot be debated, so they are listed "
                               f"as scored by code, not debated, and never picked.", [c.ticker for c in cands])
        cands = self.order(cands)
        for i, c in enumerate(cands, start=1):
            c.rank = i
        shown = [NotDebated(ticker=c.ticker, rank=i, overall_score=_r(c.overall, 2), scorecard_id=self.book.item_id(c.ticker))
                 for i, c in enumerate(not_deb, start=1)][:self.s.advisor_starter_not_debated_shown]
        return cands, exclusions, shown, len(not_deb)

    def order(self, cands: list[_Cand]) -> list[_Cand]:
        """Rule 2's order (the ranking's: fit score high first, then ticker). Beginners (rule 5): within a tie at 0.1, lower 250-day volatility
        first, then higher 20-day median traded value, then ticker."""
        if self.req.experience != "beginner":
            self.t("R2_RANK", "ranked by the goal-weighted fit score (high first, ties by ticker); a fit score, not a return forecast.")
            return cands
        big = float("inf")
        out = sorted(cands, key=lambda c: (-round(c.overall, TIE_DECIMALS), c.vol_250 if c.vol_250 is not None else big,
                                           -(c.median_value_20 or 0.0), c.ticker))
        moved = [a.ticker for a, b in zip(cands, out) if a.ticker != b.ticker]
        self.t("R2_RANK", "ranked by the goal-weighted fit score (high first); a fit score, not a return forecast.")
        self.t("R5_BEGINNER_TIEBREAK", "beginner: equal fit scores at 0.1 are ordered by lower 250-day volatility, then higher liquidity "
                                       + (f"(order changed for {', '.join(sorted(moved))})." if moved else "(no tie changed the order)."), sorted(moved))
        return out

    # --- rules 2, 3 and 6 ----------------------------------------------------------------------------------------------------------------
    def corr(self, a: str, b: str) -> float | None:
        key = (min(a, b), max(a, b))
        if key not in self._corr:
            r = self.view.daily_returns(list(key), self.L)
            ok = len(r) >= self.s.advisor_starter_min_joint_days and all(k in r for k in key)
            c = float(r[key[0]].corr(r[key[1]])) if ok else float("nan")
            self._corr[key] = None if c != c else c
        return self._corr[key]

    def n_positions(self) -> tuple[int, int]:
        investable = self.amount * (1 - self.risk.cash_reserve)
        by_amount = int(math.floor(investable / self.s.advisor_starter_min_position_pkr + 1e-9))
        n = max(1, min(self.max_stocks, by_amount))
        self.t("R3_POSITIONS", f"investable PKR {investable:,.0f} (after the {self.risk.cash_reserve:.0%} cash reserve) / minimum sensible position "
                               f"PKR {self.s.advisor_starter_min_position_pkr:,.0f} = {by_amount}; the {self.level} level allows {self.max_stocks}{self.max_stocks_note}; "
                               f"target {n} stock(s).")
        if by_amount < self.max_stocks:
            self.t("R3_SMALL_AMOUNT", f"the amount, not the level, limits the number of stocks to {n}.")
            if n <= 2:
                self.notes.append(f"This is a small amount: only {n} stock(s) make sense with PKR {self.amount:,.0f}, because positions under about "
                                  f"PKR {self.s.advisor_starter_min_position_pkr:,.0f} are not worth their fees and lots. With so few stocks one "
                                  f"stock's fall moves the whole portfolio.")
        if self.risk.max_weight * self.amount < self.s.advisor_starter_min_position_pkr:
            self.notes.append(f"The {self.level} weight cap ({self.risk.max_weight:.0%} of PKR {self.amount:,.0f} = PKR "
                              f"{self.risk.max_weight * self.amount:,.0f}) is below the minimum sensible position, so each position is small "
                              f"and most of the amount stays in cash.")
        return n, by_amount

    def walk(self, cands: list[_Cand], n: int, exclude: frozenset[str] = frozenset()) -> tuple[list[_Cand], list[Skip], list[Swap]]:
        """Rule 2 (and rule 6 when views are given), without writing the trace (`trace_walk` does, once). A swapped stock's replacement is the
        stock that entered the plan because of the swaps: the walk is also run without the views, and the stocks taken only with them are
        paired, in rank order, with the swapped stocks. `exclude`: picks dropped by the minimum-position rule (D48 P1), passed over silently
        (they are recorded as R4_MIN_POSITION skips)."""
        taken, skips, swaps = self._walk(cands, n, self.views, exclude)
        out_swaps = swaps
        if swaps:
            without, _, _ = self._walk(cands, n, {}, exclude)
            before = {c.ticker for c in without}
            newcomers = [c.ticker for c in taken if c.ticker not in before]
            out_swaps = [sw.model_copy(update={"replaced_by": newcomers[i] if i < len(newcomers) else None}) for i, sw in enumerate(swaps)]
        return taken, skips, out_swaps

    def trace_walk(self, taken: list[_Cand], skips: list[Skip], out_swaps: list[Swap], n: int) -> None:
        mc, cap_g = self.risk.max_correlation, self.s.advisor_starter_max_per_group
        self.t("R2_CORRELATION", f"correlation limit {mc:g} ({self.level}, app/portfolio/risk.py) on raw daily returns, last {self.L} trading days "
                                 f"to {self.d}: {sum(s.rule == 'R2_CORRELATION' for s in skips)} candidate(s) skipped.",
               [s.ticker for s in skips if s.rule == "R2_CORRELATION"])
        self.t("R2_GROUP_CAP", f"at most {cap_g} picks per sector-proxy group ({self.book.proxy.note}; threshold {self.book.proxy.used_corr:g}): "
                               f"{sum(s.rule == 'R2_GROUP_CAP' for s in skips)} candidate(s) skipped.",
               [s.ticker for s in skips if s.rule == "R2_GROUP_CAP"])
        for sw in out_swaps:
            self.t("R6_DEBATE_SWAP", f"{sw.ticker} (rank {sw.rank}) not picked: {sw.reason}; "
                                     + (f"{sw.replaced_by} entered the plan in its place." if sw.replaced_by else "no candidate was left to replace it."),
                   [sw.ticker] + ([sw.replaced_by] if sw.replaced_by else []))
        if len(taken) < n:
            self.notes.append(f"Only {len(taken)} of the {n} stocks the amount allows passed every rule on {self.d}; the rest stays in cash.")

    def _walk(self, cands: list[_Cand], n: int, views: Mapping[str, DebateView],
              exclude: frozenset[str] = frozenset()) -> tuple[list[_Cand], list[Skip], list[Swap]]:
        taken: list[_Cand] = []
        skips: list[Skip] = []
        swaps: list[Swap] = []
        mc, cap_g = self.risk.max_correlation, self.s.advisor_starter_max_per_group
        lot_cap = self.risk.max_weight * self.amount
        for c in cands:
            if len(taken) >= n:
                break
            if c.ticker in exclude:
                continue
            same = [p.ticker for p in taken if c.group is not None and p.group == c.group]
            if len(same) >= cap_g:
                skips.append(Skip(ticker=c.ticker, rank=c.rank, rule="R2_GROUP_CAP",
                                  reason=f"its group {self.book.proxy.label_of(c.ticker)} already has {len(same)} picks ({', '.join(same)}); "
                                         f"the limit is {cap_g}"))
                continue
            bad = None
            for p in taken:
                x = self.corr(c.ticker, p.ticker)
                if x is None:
                    bad = (f"its correlation with {p.ticker} is unknown (fewer than {self.s.advisor_starter_min_joint_days} common return days in the "
                           f"last {self.L} to {self.d})")
                    break
                if x > mc:
                    bad = f"daily-return correlation with {p.ticker} is {x:.2f} over the last {self.L} trading days to {self.d}, above {mc:g}"
                    break
            if bad:
                skips.append(Skip(ticker=c.ticker, rank=c.rank, rule="R2_CORRELATION", reason=bad))
                continue
            lot = self.data.lot_size(c.ticker).shares
            one = lot * c.price * (1 + side_pct("buy", c.price, self.s) / 100)
            if one > lot_cap:
                skips.append(Skip(ticker=c.ticker, rank=c.rank, rule="R4_LOTS",
                                  reason=f"one lot ({lot} share(s) at PKR {c.price:,.2f}, fees included: PKR {one:,.2f}) is more than the weight cap "
                                         f"allows (PKR {lot_cap:,.2f})"))
                continue
            v = views.get(c.ticker)
            if v is not None:
                why = debate_problem(v, self.s.advisor_starter_composite_min)
                if why:
                    swaps.append(Swap(ticker=c.ticker, rank=c.rank, reason=why, run_id=v.run_id, replaced_by=None))
                    continue
            taken.append(c)
        return taken, skips, swaps

    # --- rule 4 --------------------------------------------------------------------------------------------------------------------------
    def weights(self, taken: list[str], scores: Mapping[str, float] | None = None) -> tuple[dict[str, float], str, str]:
        """Target weights as shares of the amount (sum <= 1 - cash reserve, each <= max_weight), the method in words and its short name
        (`kind`, used to name the cause when a pick gets too little money). Writes no trace (`trace_weights` does, once)."""
        k, risk = len(taken), self.risk
        sleeve = 1 - risk.cash_reserve
        cap = min(1.0, risk.max_weight / sleeve)                    # the cap inside the invested part
        if k == 0:
            return {}, "none (no pick)", "none"
        if k * cap <= 1 + 1e-12:
            w = {t: min(risk.max_weight, sleeve) for t in taken}
            method = (f"every pick at the {risk.max_weight:.0%} weight cap: {k} stock(s) x {risk.max_weight:.0%} cannot reach the "
                      f"{sleeve:.0%} that could be invested")
            return w, method, "the weight cap"
        r = self.view.daily_returns(taken, self.L)
        x, method, kind = self._sleeve(r, taken, cap, scores or {})
        return {t: float(x[i]) * sleeve for i, t in enumerate(taken)}, method, kind

    def trace_weights(self, w: dict[str, float], method: str, taken: list[str]) -> None:
        risk = self.risk
        self.t("R4_CASH_RESERVE", f"cash reserve {risk.cash_reserve:.0%} of the amount ({self.level}, app/portfolio/risk.py).")
        if not taken:
            return
        self.t("R4_WEIGHTS", f"weights: {method}.", list(taken))
        self.t("R4_WEIGHT_CAP", f"no stock above {risk.max_weight:.0%} of the amount; invested share before lots {sum(w.values()):.2%} "
                                f"(cash reserve {risk.cash_reserve:.0%}).")

    def min_position_floor(self) -> float:
        """D48 P1: a pick's budget must reach the minimum position, or the weight cap of the amount if that is smaller (a pick AT the cap can get
        no more, so it is never dropped for being small; the small-amount cash is shown instead, P3)."""
        return min(self.s.advisor_starter_min_position_pkr, self.risk.max_weight * self.amount)

    def too_small(self, taken: list[_Cand], w: dict[str, float], kind: str) -> list[Skip]:
        """Picks whose budget is under `min_position_floor`, each with the cause named (D48 P1)."""
        floor = self.min_position_floor()
        out = []
        for c in taken:
            budget = w[c.ticker] * self.amount
            if budget >= floor - 0.005:
                continue
            if budget < 0.005:
                why = f"{kind} gave it no weight (0 % of the amount)"
            else:
                why = f"{kind} gave it {w[c.ticker]:.2%} of the amount (PKR {budget:,.0f})"
            out.append(Skip(ticker=c.ticker, rank=c.rank, rule="R4_MIN_POSITION",
                            reason=f"{why}, under the minimum position of PKR {floor:,.0f}; dropped, the next candidate taken and the weights "
                                   f"recomputed"))
        return out

    def choose(self, cands: list[_Cand], n: int) -> tuple[list[_Cand], list[Skip], list[Swap], dict[str, float], str, list[Skip]]:
        """Rules 2, 4 and 6 together (D48 P1): walk, weight, and while a pick's budget is under the minimum position, drop it, walk on to the
        next candidate and weight again. Ends because every round drops at least one more candidate, and a set whose picks all sit at the cap
        drops nothing."""
        dropped: list[Skip] = []
        exclude: frozenset[str] = frozenset()
        for _ in range(len(cands) + 1):
            taken, skips, swaps = self.walk(cands, n, exclude)
            w, method, kind = self.weights([c.ticker for c in taken], {c.ticker: c.overall for c in taken})
            small = self.too_small(taken, w, kind)
            if not small:
                break
            dropped += small
            exclude = exclude | {x.ticker for x in small}
        self.trace_walk(taken, skips, swaps, n)
        self.trace_weights(w, method, [c.ticker for c in taken])
        floor = self.min_position_floor()
        self.t("R4_MIN_POSITION", (f"after weighting, {len(dropped)} pick(s) had a budget under PKR {floor:,.0f} and were replaced by the next "
                                   f"candidates: " + "; ".join(f"{x.ticker} ({x.reason.split(', under')[0]})" for x in dropped) + ".")
               if dropped else f"every pick's budget reaches PKR {floor:,.0f} (the minimum position, or the weight cap if smaller).",
               [x.ticker for x in dropped])
        return taken, skips + dropped, swaps, w, method, dropped

    def _sleeve(self, r: pd.DataFrame, taken: list[str], cap: float, scores: Mapping[str, float]) -> tuple[np.ndarray, str, str]:
        """Weights inside the invested part, by the level's method in ADVISOR_STARTER_WEIGHTS (D48):
        - blend (the default at every level): ADVISOR_STARTER_MV_SHARE of minimum variance + the rest in fit-score-tilted near-equal weights
          (100 / 50 / 0 % minimum variance at conservative / moderate / aggressive). Both parts are capped, so the blend is too;
        - min_variance: minimum variance alone (inverse volatility when the covariance is unstable or too short; equal weights when even that has
          too few returns);
        - inverse_vol: inverse volatility alone."""
        method = self.s.advisor_starter_weights[self.level]
        if method == "blend":
            return self._blend(r, taken, cap, scores)
        if method == "min_variance":
            return self._min_variance(r, taken, cap)
        cols = sorted(taken)                                  # inverse_vol
        if len(r) >= 2 and all(t in r for t in cols):
            w = project_capped_simplex(inverse_vol(r[cols].to_numpy(dtype=float)), cap)
            return (self._reorder(w, cols, taken), f"inverse volatility (the {self.level} level's method, D48) on {len(r)} joint daily returns "
                                                   f"({r.index[0]} to {r.index[-1]}), capped at {cap:.2%} of the invested part",
                    "inverse volatility")
        w = project_capped_simplex(np.full(len(cols), 1 / len(cols)), cap)
        return (self._reorder(w, cols, taken), f"equal weights (fallback: only {len(r)} joint daily returns, too few for inverse volatility)",
                "equal weights")

    def _tilted(self, taken: list[str], cap: float, scores: Mapping[str, float]) -> np.ndarray:
        """Near-equal weights tilted by the fit score (in proportion to each pick's goal-weighted fit score, 0 to 100), capped (D48). The fit
        scores of the picks are close to each other, so the weights stay near equal; a fit score is not a return forecast."""
        x = np.array([max(float(scores.get(t, 0.0)), 1e-6) for t in taken])
        return project_capped_simplex(x / x.sum(), cap)

    def _blend(self, r: pd.DataFrame, taken: list[str], cap: float, scores: Mapping[str, float]) -> tuple[np.ndarray, str, str]:
        share = float(self.s.advisor_starter_mv_share[self.level])
        tilt_text = f"fit-score-tilted near-equal weights (in proportion to each pick's fit score) capped at {cap:.2%} of the invested part"
        if share <= 0:
            return (self._tilted(taken, cap, scores), f"{tilt_text} (the {self.level} level: 0 % minimum variance, D48)",
                    "the score-tilted weighting")
        mv, mv_text, mv_kind = self._min_variance(r, taken, cap)
        if share >= 1:
            return mv, f"{mv_text} (the {self.level} level: 100 % minimum variance, D48)", mv_kind
        w = share * mv + (1 - share) * self._tilted(taken, cap, scores)
        return (w, f"blend (D48): {share:.0%} {mv_text} + {1 - share:.0%} {tilt_text}",
                f"the {share:.0%} / {1 - share:.0%} blend of {mv_kind} and score-tilted weights")

    def _min_variance(self, r: pd.DataFrame, taken: list[str], cap: float) -> tuple[np.ndarray, str, str]:
        """Minimum variance (inverse volatility when the covariance is unstable or too short; equal weights when even that has too few returns)."""
        cols = sorted(taken)
        if len(r) >= self.s.advisor_starter_min_joint_days and all(t in r for t in cols):
            m = r[cols].to_numpy(dtype=float)
            cov = np.cov(m, rowvar=False, ddof=1)
            eig = np.linalg.eigvalsh(cov)
            cond = float(eig.max() / eig.min()) if eig.min() > 0 else float("inf")
            if cond <= self.s.advisor_starter_max_cov_condition:
                w = min_variance(cov, cap)
                why = f"minimum variance on {len(r)} joint daily returns ({r.index[0]} to {r.index[-1]}), cap {cap:.2%} of the invested part"
                return self._reorder(w, cols, taken), why, "minimum variance"
            reason = f"the covariance is unstable (condition number {cond:.3g} above {self.s.advisor_starter_max_cov_condition:g})"
        else:
            reason = f"only {len(r)} joint daily returns (fewer than {self.s.advisor_starter_min_joint_days})"
        if len(r) >= 2 and all(t in r for t in cols):
            w = project_capped_simplex(inverse_vol(r[cols].to_numpy(dtype=float)), cap)
            return (self._reorder(w, cols, taken), f"inverse volatility (fallback: {reason}), capped at {cap:.2%} of the invested part",
                    "inverse volatility")
        w = project_capped_simplex(np.full(len(cols), 1 / len(cols)), cap)
        return (self._reorder(w, cols, taken), f"equal weights (fallback: {reason}; too few returns even for inverse volatility)",
                "equal weights")

    @staticmethod
    def _reorder(w: np.ndarray, cols: list[str], taken: list[str]) -> np.ndarray:
        by = dict(zip(cols, w))
        return np.array([by[t] for t in taken])

    def budget_p(self, weight: float) -> int:
        """A pick's budget in paisa: rounded DOWN, so the budgets never add up to more than the invested part."""
        return int(math.floor(weight * _paisa(self.amount)))

    def lots(self, taken: list[_Cand], w: dict[str, float]) -> tuple[list[dict], list[str]]:
        out, dropped = [], []
        for c in taken:
            budget = self.budget_p(w[c.ticker])
            lot = self.data.lot_size(c.ticker).shares
            buy_pct = side_pct("buy", c.price, self.s)
            shares = round_down_to_lot(_pkr(budget) / (c.price * (1 + buy_pct / 100)), lot)
            while shares > 0:
                f = fees("buy", shares, c.price, self.s)
                if _paisa(shares * c.price) + _paisa(f.total_pkr) <= budget:
                    break
                shares -= lot
            if shares <= 0:
                dropped.append(c.ticker)
                continue
            f = fees("buy", shares, c.price, self.s)
            out.append({"cand": c, "shares": shares, "lot": lot, "value_p": _paisa(shares * c.price), "fees": f, "fee_p": _paisa(f.total_pkr),
                        "target": w[c.ticker]})
        self.t("R4_LOTS", f"rounded down to whole lots, buy fees included (fees.py, rates TO CONFIRM); dropped (cannot buy one lot): "
                          f"{', '.join(dropped) or 'none'}.", dropped)
        if dropped:
            self.notes.append(f"{', '.join(dropped)}: one lot does not fit the share the weights gave it; its money stays in cash.")
        return out, dropped

    # --- rule 5 --------------------------------------------------------------------------------------------------------------------------
    def tranches(self, pos: list[dict]) -> list[Tranche]:
        out: list[Tranche] = []
        if not pos:
            return out
        if self.req.experience == "beginner":
            n = self.s.advisor_starter_tranches
            weeks = self.s.advisor_starter_tranche_weeks
            for i in range(n):
                items = []
                for p in pos:
                    lots = p["shares"] // p["lot"]
                    k = lots // n + (1 if i < lots % n else 0)
                    if k:
                        items.append(self._item(p, k * p["lot"]))
                if items:
                    out.append(self._tranche(f"Tranche {i + 1} of {n}, week {i * weeks}", "initial", items, week=i * weeks,
                                             note=f"a suggestion, not an order: buying in {n} parts {weeks} weeks apart spreads the entry price "
                                                  f"over time, so one bad day matters less; sizes are at the closes of {self.d}, later prices will differ"))
            single = sum(p["fee_p"] for p in pos)
            split = sum(_paisa(i.fees_pkr) for tr in out for i in tr.items)
            self.t("R5_TRANCHES", f"beginner: {len(out)} tranche(s), {weeks} weeks apart (suggestion, not executed); fees in tranches PKR "
                                  f"{_pkr(split):,.2f} vs PKR {_pkr(single):,.2f} in one purchase.")
        top = self.req.monthly_topup or 0.0
        months = self.s.advisor_starter_topup_months
        if top > 0 and months > 0:
            total_v = sum(p["value_p"] for p in pos)
            sleeve = (1 - self.risk.cash_reserve) * self.vol_scale         # a retried plan (D49) keeps the same share of each top-up in cash
            for m in range(1, months + 1):
                items = []
                for p in pos:
                    c = p["cand"]
                    budget = top * sleeve * p["value_p"] / total_v
                    sh = round_down_to_lot(budget / (c.price * (1 + side_pct("buy", c.price, self.s) / 100)), p["lot"])
                    while sh > 0 and (sh * c.price + fees("buy", sh, c.price, self.s).total_pkr) > budget + 1e-9:
                        sh -= p["lot"]
                    if sh > 0:
                        items.append(self._item(p, sh))
                out.append(self._tranche(f"Monthly top-up, month {m}", "topup", items, month=m,
                                         note=f"indicative: PKR {top:,.0f} a month in the picks' proportions, {self.risk.cash_reserve:.0%} kept in "
                                              f"cash, at the closes of {self.d}; later prices will differ and the picks should be re-checked"))
            self.t("R5_TOPUP", f"monthly top-up PKR {top:,.0f} shown for {months} month(s) in the picks' proportions (indicative).")
        return out

    def _item(self, p: dict, shares: int) -> TrancheItem:
        c = p["cand"]
        f = fees("buy", shares, c.price, self.s)
        v = _paisa(shares * c.price)
        return TrancheItem(ticker=c.ticker, lots=shares // p["lot"], shares=shares, value_pkr=_pkr(v), fees_pkr=f.total_pkr,
                           cost_pkr=_pkr(v + _paisa(f.total_pkr)))

    @staticmethod
    def _tranche(label: str, kind: str, items: list[TrancheItem], week: int | None = None, month: int | None = None, note: str = "") -> Tranche:
        return Tranche(label=label, kind=kind, week=week, month=month, items=items, cost_pkr=_pkr(sum(_paisa(i.cost_pkr) for i in items)),
                       fees_pkr=_pkr(sum(_paisa(i.fees_pkr) for i in items)), note=note)

    # --- rule 7 --------------------------------------------------------------------------------------------------------------------------
    def risk_stats(self, pos: list[dict]) -> tuple[PortfolioRisk | None, pd.DataFrame]:
        tickers = [p["cand"].ticker for p in pos]
        r = self.view.daily_returns(tickers, self.L) if tickers else pd.DataFrame()
        if not tickers or len(r) < 2 or any(t not in r for t in tickers):
            return None, r
        w = np.array([_pkr(p["value_p"]) / self.amount for p in pos])
        pr = r[tickers].to_numpy(dtype=float) @ w
        vol, dd = ann_vol(pr), max_drawdown(pr)
        band = band_label(vol, dd, self.level, self.req.goal, self.s)
        src = f"computed from {self.data.market.name}"
        self.t("R7_RISK_BAND", f"portfolio (cash at 0 %) volatility {vol:.2f} % a year and worst drawdown {dd:.2f} % over {len(r)} joint daily returns "
                               f"{r.index[0]} to {r.index[-1]} ({src}): {band.text} ({band.reason}).")
        return PortfolioRisk(volatility_pct=_r(vol, 2), worst_drawdown_1y_pct=_r(dd, 2), days=len(r), first_date=r.index[0], last_date=r.index[-1],
                             source=src, method="weights of the plan held constant each day (daily rebalanced), cash earns nothing; raw close-to-close "
                                            "returns with bonus / split days dropped", band=band.as_dict()), r

    def outcomes(self, pos: list[dict], r: pd.DataFrame, fees_p: int) -> Outcomes | None:
        if not pos or r.empty:
            return None
        want = self.s.advisor_starter_horizon_days[self.req.horizon]
        h = min(want, len(r))
        values = {p["cand"].ticker: _pkr(p["value_p"]) for p in pos}
        exit_pct = {p["cand"].ticker: side_pct("sell", p["cand"].price, self.s) for p in pos}
        try:
            sim = simulate(r, values, self.amount, self.amount, h, draws=self.s.advisor_starter_sim_draws, block=self.s.sim_block_days,
                           seed=self.s.sim_seed, fees_now_pkr=_pkr(fees_p), exit_fee_pct=exit_pct, target_pct=0.0, max_loss_per_day_pct=0.0)
        except ValueError as e:
            self.notes.append(f"No range of outcomes: {e}.")
            return None
        if sim is None:
            return None
        cut = []
        if h < want:
            cut.append(f"{want} trading days were asked for this horizon but only {h} days of joint history exist, so {h} are simulated")
        if self.req.horizon != "under_1y":
            cut.append(f"the horizon is {HORIZON_TEXT[self.req.horizon]}, but only {h} trading days (about {h / 250:.1f} year) are simulated: the "
                       f"history used is {self.L} trading days; longer holding periods can end further from the start, up or down")
        note = ("block bootstrap of the picks' joint daily returns (blocks of {b} days, seed {seed}); each draw stitches historical blocks, so it is "
                "a resampling of one year of history, not a forecast; P&L of the whole amount (cash earns nothing) after buying fees now and "
                "selling fees at the end; capital-gains tax not included").format(b=self.s.sim_block_days, seed=self.s.sim_seed)
        if cut:
            note += "; " + "; ".join(cut)
        self.t("R7_OUTCOMES", f"over {h} trading days: 80 % of draws between {sim.p10_pct:.2f} % and {sim.p90_pct:.2f} % (average "
                              f"{sim.mean_pct:.2f} %), a loss in {sim.share_loss:.0%} of draws; fees included; {sim.n_draws} draws on {sim.n_rows} "
                              f"days {sim.first_date} to {sim.last_date}.")
        return Outcomes(horizon=self.req.horizon, days_requested=want, days_simulated=h, draws=sim.n_draws, block_days=sim.block_days, seed=sim.seed,
                        history_rows=sim.n_rows, first_date=r.index[0], last_date=r.index[-1], mean_pct=_r(sim.mean_pct, 2),
                        median_pct=_r(sim.median_pct, 2), p10_pct=_r(sim.p10_pct, 2), p90_pct=_r(sim.p90_pct, 2), share_loss=_r(sim.share_loss, 4),
                        source=f"computed from {self.data.market.name}", note=note)

    # --- the plan ------------------------------------------------------------------------------------------------------------------------
    def unallocated_note(self, unalloc_p: int, k: int, n: int, by_amount: int, n_cands: int) -> str | None:
        """D48 P3: when the weight caps leave money uninvested beyond the reserve, say how much, why, and that the caps are not raised to place it."""
        if unalloc_p <= 0 or k == 0:                          # an empty plan has its own note
            return None
        risk = self.risk
        if k < n:
            cause = (f"only {k} of the {n} stocks the amount allows passed every rule on {self.d} ({n_cands} debatable candidates after the "
                     f"screens)")
        elif by_amount < self.max_stocks:
            cause = (f"the amount allows only {n} stock(s) of at least PKR {self.s.advisor_starter_min_position_pkr:,.0f} (the minimum sensible "
                     f"position) after the reserve")
        else:
            cause = f"the {self.level} level holds at most {self.max_stocks} stocks"
        return (f"Cash not invested: PKR {_pkr(unalloc_p):,.2f} ({_pkr(unalloc_p) / self.amount:.0%} of the amount) stays in cash on top of the "
                f"{risk.cash_reserve:.0%} reserve. Each stock is capped at {risk.max_weight:.0%} of the amount (the {self.level} level's limit) "
                f"and {cause}, so {k} x {risk.max_weight:.0%} = {k * risk.max_weight:.0%} is the most that can be invested. The caps are not "
                f"raised to place it (D47, D48).")

    def build(self) -> StarterPlan:
        req, s = self.req, self.s
        ranking = rank(self.book, self.level, req.goal, s)
        cands, exclusions, shown, n_not_deb = self.candidates(ranking)
        n, by_amount = self.n_positions()
        taken, skips, swaps, w0, method, _ = self.choose(cands, n)
        w = w0
        if self.vol_scale < 1:                               # D49 retry: the same picks, every weight scaled down; the rest stays in cash
            w = {t: x * self.vol_scale for t, x in w0.items()}
            small = self.too_small(taken, w, "the volatility target")
            if small:
                self.retry_problem = "; ".join(f"{k.ticker}: {k.reason.split(', under')[0]}" for k in small) + (
                    f", under the minimum position of PKR {self.min_position_floor():,.0f}")
        pos, _ = self.lots(taken, w)

        amount_p = _paisa(self.amount)
        value_p = sum(p["value_p"] for p in pos)
        fees_p = sum(p["fee_p"] for p in pos)
        cash_p = amount_p - value_p - fees_p
        reserve_p = _paisa(self.risk.cash_reserve * self.amount)
        # what the caps could not place (none when the weights fill the invested part); the floor residue of the budgets counts as rounding
        gap = 1 - self.risk.cash_reserve - sum(w0.values())
        unalloc_p = max(0, min(_paisa(gap * self.amount) if gap > 1e-9 else 0, amount_p - reserve_p - sum(self.budget_p(x) for x in w0.values())))
        vol_p = sum(self.budget_p(x) for x in w0.values()) - sum(self.budget_p(x) for x in w.values())   # D49: held back by the retry
        rounding_p = cash_p - reserve_p - unalloc_p - vol_p
        unalloc_note = self.unallocated_note(unalloc_p, len(taken), n, by_amount, len(cands))
        if unalloc_note:
            self.notes.insert(0, unalloc_note)                  # shown first (D48 P3)
        risk_stats, r = self.risk_stats(pos)
        outcomes = self.outcomes(pos, r, fees_p)
        tranches = self.tranches(pos)

        picks: list[Pick] = []
        rank_of = {c.ticker: c.rank for c in cands}
        others = [p["cand"].ticker for p in pos]
        for p in pos:
            c: _Cand = p["cand"]
            info = self.data.universe.get(c.ticker)
            v = self.views.get(c.ticker)
            corr = [self.corr(c.ticker, o) for o in others if o != c.ticker]
            corr = [x for x in corr if x is not None]
            rules = ["R1_UNIVERSE", "R1_AVOID", "R1_STALE", "R1_LIMIT", "R1_BREAK", "R1_LIQUIDITY", "R1_ORDER_SIZE", "R1_FEES", "R1_GOAL_FILTER",
                     "R1_DEBATABLE", "R2_RANK", "R2_CORRELATION", "R2_GROUP_CAP", "R4_WEIGHTS", "R4_WEIGHT_CAP", "R4_MIN_POSITION", "R4_LOTS"]
            if req.experience == "beginner":
                rules.insert(11, "R5_BEGINNER_TIEBREAK")
            rules.append("R6_DEBATED" if v is not None else "R6_NOT_DEBATED")
            sid = self.book.item_id(c.ticker)
            text = (f"Rank {c.rank} of {len(cands)} debatable candidates for the goal {req.goal} at {self.level} (fit score {c.overall:.1f}, "
                    f"{sid}; a fit score, not a return forecast). Passed every screen and the goal's filter on {self.d}. "
                    + (f"Highest correlation with another pick {max(corr):.2f} (limit {self.risk.max_correlation:g}). " if corr else "")
                    + f"Group {self.book.proxy.label_of(c.ticker)}.")
            depth = self.data.evidence_depth(c.ticker, req.as_of).depth
            lot = self.data.lot_size(c.ticker)
            picks.append(Pick(ticker=c.ticker, name=info.company_name if info else c.ticker, rank=rank_of[c.ticker], overall_score=_r(c.overall, 2),
                              sector_proxy=self.book.proxy.label_of(c.ticker), lots=p["shares"] // p["lot"], lot_size=p["lot"],
                              lot_size_status=lot.status, shares=p["shares"], price_pkr=c.price, price_date=req.as_of,
                              price_source=self.data.market.name, value_pkr=_pkr(p["value_p"]), fees=p["fees"],
                              cost_pkr=_pkr(p["value_p"] + p["fee_p"]), target_weight=_r(p["target"], 6),
                              weight=_r(_pkr(p["value_p"]) / self.amount, 6), max_corr_with_picks=_r(max(corr), 4) if corr else None,
                              why=Why(scorecard_id=sid, rules=rules, text=text), evidence_depth=depth, debate=v,
                              status="debated" if v is not None else "not_yet_debated"))
        to_debate = [p.ticker for p in picks if p.status == "not_yet_debated"]
        if to_debate:
            self.t("R6_NOT_DEBATED", f"not yet debated: {', '.join(to_debate)}; the plan is preliminary until their debates pass rule 6.", to_debate)
        debated = [p.ticker for p in picks if p.status == "debated"]
        if debated:
            self.t("R6_DEBATED", f"debated and passed rule 6: {', '.join(debated)}.", debated)
        status = "empty" if not picks else ("final" if not to_debate else "preliminary")
        if not picks:
            self.notes.append(f"No stock passed every rule for the goal {req.goal} at {self.level} on {self.d}; the whole amount stays in cash.")

        lot0 = self.data.lot_size(picks[0].ticker if picks else "X")
        assumptions = [f"Lot size {lot0.shares} share(s) for every stock: {lot0.status} ({lot0.note}).",
                       "Fees: broker commission, sales tax on it, exchange / clearing charges and CVT from the FEE_* settings, rates TO CONFIRM "
                       "with your broker (app/portfolio/fees.py, D38).",
                       NOT_MODELLED_TAX,
                       f"Minimum sensible position PKR {s.advisor_starter_min_position_pkr:,.0f} and the fee limit {s.advisor_starter_max_fee_share_pct:g} % "
                       f"of the value are starting values, team to confirm (D47).",
                       f"Prices are the closes of {self.d} from {self.data.market.name}; candidates are the tickers in that data (today's list, so "
                       f"stocks that left it are missing: survivorship)."]
        not_scored = list(ranking.not_scored)
        return StarterPlan(plan_id=plan_id(req, self.level, self.views, self.data.market.name, s, self.vol_scale), as_of=req.as_of, risk_level=self.level,
                           goal=req.goal, horizon=req.horizon, experience=req.experience, amount_pkr=self.amount, price_source=self.data.market.name,
                           status=status, final=status == "final", to_debate=to_debate, picks=picks, n_positions_target=n,
                           min_position_pkr=s.advisor_starter_min_position_pkr, invested_pkr=_pkr(value_p), total_fees_pkr=_pkr(fees_p),
                           cash_left_pkr=_pkr(cash_p),
                           cash=CashBreakdown(total_pkr=_pkr(cash_p), reserve_pkr=_pkr(reserve_p), unallocated_by_caps_pkr=_pkr(unalloc_p),
                                              unallocated_pct=_r(_pkr(unalloc_p) / self.amount, 6), unallocated_note=unalloc_note,
                                              lot_rounding_pkr=_pkr(rounding_p), held_for_volatility_pkr=_pkr(vol_p)),
                           weights_method=method, risk=risk_stats, outcomes=outcomes, tranches=tranches, swaps=swaps, skips=skips,
                           exclusions=exclusions, scored_not_debated=shown, scored_not_debated_total=n_not_deb, not_scored=not_scored,
                           assumptions=assumptions, notes=self.notes, trace=self.trace)


def _check(req: StarterRequest, data: AdvisorData, views: Mapping[str, DebateView]) -> None:
    latest = data.market.latest_date()
    if latest is None:
        raise StarterInputError(f"{data.market.name} has no prices")
    if req.as_of > latest:
        raise StarterInputError(f"as_of {req.as_of} is after the newest price in {data.market.name} ({latest}); nothing is fetched to fill the gap")
    if not data.market.has_day(req.as_of):
        raise StarterInputError(f"{req.as_of} is not a trading day in {data.market.name} (no stock has a price on it); pick a trading day")
    for t, v in views.items():
        if v.as_of is not None and v.as_of > req.as_of:
            raise StarterInputError(f"the debate view for {t} is dated {v.as_of}, after as_of {req.as_of} (look-ahead)")


def build_starter(req: StarterRequest, data: AdvisorData, debate_views: Mapping[str, DebateView] | None = None,
                  settings: Settings | None = None, *, variants: bool = True) -> StarterPlan:
    """The starter plan at the request's risk level, with a safer and a riskier variant (same rules, neighbouring levels; none beyond the ends).
    Deterministic: the same inputs give the same plan. Call it again with debate_views once the picks are debated.
    D49: every level's plan (the variants too) that is above its band is retried once (`_plan_at`); the requested plan, if still above, is not
    recommended and the plan one level safer is shown when it fits the requested band (`_band_swap`)."""
    s = settings or data.settings
    views = {t.strip().upper(): v for t, v in (debate_views or {}).items()}
    _check(req, data, views)
    level = to_risk_level(req.risk_level)
    book = data.scorebook(req.as_of)
    view = data.as_of_view(req.as_of)                 # one view per as_of, kept by AdvisorData (D48 P5)
    built: dict[str, StarterPlan] = {}

    def at(lv: str) -> StarterPlan:                   # each level's plan is built once
        if lv not in built:
            built[lv] = _plan_at(req, lv, data, views, s, book, view)
        return built[lv]

    plan = at(level)
    plan, shown = _band_swap(plan, req, level, at, s)
    if not variants:
        return plan
    i = LEVEL_ORDER.index(shown)
    out, notes = {}, []
    if i > 0:
        out["safer"] = at(LEVEL_ORDER[i - 1])
    else:
        notes.append(f"No safer variant: {shown} is the safest level.")
    if i < len(LEVEL_ORDER) - 1:
        out["riskier"] = at(LEVEL_ORDER[i + 1])
    else:
        notes.append(f"No riskier variant: {shown} is the riskiest level.")
    labels = {k: (v.risk.band["label"] if v.risk else "no picks") + ("" if v.recommended else ", not recommended") for k, v in out.items()}
    plan.trace.append(TraceEntry(rule="R7_VARIANTS", text="variants with the same rules: " + (
        ", ".join(f"{k} at {v.risk_level} ({labels[k]} for {v.risk_level})" for k, v in out.items()) or "none") + ". " + " ".join(notes)))
    return plan.model_copy(update={"variants": out, "variant_notes": notes})


def _label(plan: StarterPlan) -> str | None:
    return plan.risk.band["label"] if plan.risk is not None else None


def retry_scale(plan: StarterPlan, view: AsOfView, lookback: int, target_vol: float, target_dd: float) -> float:
    """D49: the share k (0 < k <= 1) of every weight that brings the plan to the targets on the same joint daily returns its risk was measured on.
    Volatility scales exactly with k (cash earns nothing); the worst drawdown does not (compounding), so its k is found by bisection on the
    plan's own daily path. The smaller of the two is used."""
    tickers = [x.ticker for x in plan.picks]
    r = view.daily_returns(tickers, lookback)
    w = np.array([x.value_pkr / plan.amount_pkr for x in plan.picks])
    pr = r[tickers].to_numpy(dtype=float) @ w
    vol = ann_vol(pr)
    k_vol = min(1.0, target_vol / vol) if vol > 0 else 1.0
    if max_drawdown(pr) <= target_dd:
        return k_vol
    lo, hi = 0.0, 1.0                                    # max_drawdown(k x pr) grows with k: largest k with drawdown <= target
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if max_drawdown(mid * pr) <= target_dd else (lo, mid)
    return min(k_vol, lo)


def _plan_at(req: StarterRequest, lv: str, data: AdvisorData, views: Mapping[str, DebateView], s: Settings, book: ScoreBook,
             view: AsOfView) -> StarterPlan:
    """One level's plan, with D49's rule for a plan above its band: retry ONCE with the same picks and every weight scaled by the k of
    `retry_scale`, aiming at ADVISOR_STARTER_VOL_RETRY_SHARE of the band's upper edges (volatility and worst drawdown), so the plan sits inside
    the band and the rest of the money stays in cash. The retried plan is used only if it is no longer above its band and no pick falls under the
    minimum position; otherwise the first plan is kept and marked not recommended, with a plain warning first."""
    p0 = _Planner(req, lv, data, views, s, book, view).build()
    if _label(p0) != "above":
        return p0
    r0 = p0.risk
    if not s.advisor_starter_vol_retry:
        return _not_recommended(p0, lv, req, "no retry was made (ADVISOR_STARTER_VOL_RETRY is off)", None)
    band = band_for(lv, req.goal, s)
    share = s.advisor_starter_vol_retry_share
    tv, td = share * band.vol_high, share * band.drawdown_high
    k = retry_scale(p0, view, s.history_lookback_days, tv, td)
    pl = _Planner(req, lv, data, views, s, book, view, vol_scale=k)
    p1 = pl.build()
    after = _label(p1)
    head = (f"retried once with the same picks and every weight scaled to {k:.1%} of the first plan's, aiming at {tv:.2f} % volatility and "
            f"{td:.2f} % worst drawdown ({share:.0%} of the {lv} {req.goal} band's upper edges)")
    if pl.retry_problem:
        why = f"{head}; not usable: {pl.retry_problem}"
    elif after == "above" or p1.risk is None:
        why = (f"{head}; the retried plan is still above its band (volatility {p1.risk.volatility_pct:.2f} %, worst drawdown "
               f"{p1.risk.worst_drawdown_1y_pct:.2f} %: {p1.risk.band['reason']})" if p1.risk else f"{head}; the retried plan has no picks")
    else:
        why = None
    retry = VolRetry(used=why is None, scale=_r(k, 6), target_volatility_pct=_r(tv, 2), target_drawdown_pct=_r(td, 2),
                     before_volatility_pct=r0.volatility_pct, before_drawdown_pct=r0.worst_drawdown_1y_pct,
                     after_volatility_pct=p1.risk.volatility_pct if p1.risk else None,
                     after_drawdown_pct=p1.risk.worst_drawdown_1y_pct if p1.risk else None, after_label=after,
                     reason=why or (f"{head}; the retried plan is {after} its band ({p1.risk.band['reason']})" if after != "fits"
                                    else f"{head}; the retried plan fits its band ({p1.risk.band['reason']})"))
    if why is not None:
        return _not_recommended(p0, lv, req, why, retry)
    note = (f"Kept in cash to stay inside the risk band: PKR {p1.cash.held_for_volatility_pkr:,.2f} "
            f"({p1.cash.held_for_volatility_pkr / p1.amount_pkr:.0%} of the amount). With every pick at its full weight the plan was above the "
            f"{lv} band (volatility {r0.volatility_pct:.2f} %, worst drawdown {r0.worst_drawdown_1y_pct:.2f} %: {r0.band['reason']}), so each "
            f"weight was scaled to {k:.1%} of it; the plan now has volatility {p1.risk.volatility_pct:.2f} % and worst drawdown "
            f"{p1.risk.worst_drawdown_1y_pct:.2f} % (D49).")
    notes = list(p1.notes)
    first = 1 if notes and p1.cash.unallocated_note and notes[0] == p1.cash.unallocated_note else 0   # D48 P3's cash note stays first
    notes.insert(first, note)
    return p1.model_copy(update={"vol_retry": retry, "notes": notes,
                                 "trace": list(p1.trace) + [TraceEntry(rule="R7_VOL_RETRY", text=retry.reason)]})


def _not_recommended(plan: StarterPlan, lv: str, req: StarterRequest, why: str, retry: VolRetry | None) -> StarterPlan:
    r = plan.risk
    warning = (f"Not recommended: this {lv} plan for {req.goal} is above its risk band (volatility {r.volatility_pct:.2f} %, worst drawdown "
               f"{r.worst_drawdown_1y_pct:.2f} %: {r.band['reason']}). It is riskier than the level you chose; {why}.")
    trace = list(plan.trace)
    if retry is not None:
        trace.append(TraceEntry(rule="R7_VOL_RETRY", text=retry.reason))
    trace.append(TraceEntry(rule="R7_NOT_RECOMMENDED", text=warning))
    return plan.model_copy(update={"recommended": False, "not_recommended_reason": warning, "vol_retry": retry,
                                   "notes": [warning] + list(plan.notes), "trace": trace})


def _band_swap(plan: StarterPlan, req: StarterRequest, level: str, at, s: Settings) -> tuple[StarterPlan, str]:
    """D48 P6, extended to every goal by D49. When the requested level's plan is not recommended (still above its band after the retry), the plan
    one level safer is shown instead if it is recommended and fits the REQUESTED level's band; the swap is recorded (band_swap, the first note,
    the trace) and the requested plan becomes the riskier variant. Otherwise the plan keeps its 'above' label, stays not recommended, and the
    trace says what was tried. Returns the plan to show and its level."""
    if plan.recommended or plan.risk is None:
        return plan, level
    i = LEVEL_ORDER.index(level)
    if i == 0:
        plan.trace.append(TraceEntry(rule="R7_BAND_SWAP", text=f"the plan is above its band; no safer level than {level} exists, so it keeps the "
                                                              f"'above' label and is not recommended."))
        return plan, level
    lower = LEVEL_ORDER[i - 1]
    alt = at(lower)
    if alt.risk is None:
        plan.trace.append(TraceEntry(rule="R7_BAND_SWAP", text=f"the plan is above its band; the {lower} plan has no picks, so the plan keeps the "
                                                              f"'above' label and is not recommended."))
        return plan, level
    res = band_label(alt.risk.volatility_pct, alt.risk.worst_drawdown_1y_pct, level, req.goal, s)
    if res.label != "fits" or not alt.recommended:
        plan.trace.append(TraceEntry(rule="R7_BAND_SWAP", text=(
            f"the plan is above its band; the {lower} plan was tried: volatility {alt.risk.volatility_pct:.2f} %, worst drawdown "
            f"{alt.risk.worst_drawdown_1y_pct:.2f} %, '{res.label}' for the {level} {req.goal} band ({res.reason})"
            + ("" if alt.recommended else ", and it is not recommended at its own level")
            + ", so it is not used and the plan keeps its honest 'above' label (not recommended).")))
        return plan, level
    r0 = plan.risk
    reason = (f"The {level} plan for {req.goal} was above its risk band (volatility {r0.volatility_pct:.2f} %, worst drawdown "
              f"{r0.worst_drawdown_1y_pct:.2f} %: {r0.band['reason']}) and is not recommended. The plan one level safer ({lower}) fits the "
              f"{level} band ({res.reason}), so it is shown instead; the {level} plan is the riskier variant (D48, D49).")
    swap = BandSwap(requested_level=level, shown_level=lower, requested_volatility_pct=r0.volatility_pct,
                    requested_drawdown_pct=r0.worst_drawdown_1y_pct, requested_label=r0.band["label"],
                    shown_volatility_pct=alt.risk.volatility_pct, shown_drawdown_pct=alt.risk.worst_drawdown_1y_pct, shown_label=res.label,
                    band=res.band.as_dict(), reason=reason)
    shown = alt.model_copy(update={"band_swap": swap, "notes": [reason] + list(alt.notes),
                                   "trace": list(alt.trace) + [TraceEntry(rule="R7_BAND_SWAP", text=reason)]})
    return shown, lower
