"""Q2 Analysis as an advisor: the options for one stock in the user's portfolio (advisor build plan B4a; rules: docs/advisor/advisor-stock.md; D50).

PURE code: no model call, no route, no debate run (B4b adds the route, the debates and the explanation). Every number comes from prices dated on
or before as_of, through `AdvisorData` (B1), its `ScoreBook` (B2) and its `AsOfView`; a change of risk level or goal recomputes nothing.

    build_stock(request, data, debate_views=None) -> StockPlan       the options, the recommended one and the advice counterfactual

Steps (each a rule id in the trace; the ids are in stock_schemas.STOCK_RULES):
1. Value every holding at its last close on or before as_of; equity = cash + new cash + holdings. The stock's position: weight vs the level's cap,
   unrealised gain or loss, correlation with the other holdings, rule breaches (liquidity below the level's minimum).
2. The row of the rules table from the stock's debate view (advisor-plan section 4): down_confident, up_confident or weak.
3. Candidates: the scoring universe, the starter's hard screens (R1_*), the goal's filter, not held, low correlation with every holding, the top
   ADVISOR_STOCK_CANDIDATES by fit score, debatable only; a candidate is offered only when its debate passes (not down, not contested, not abstained,
   composite >= ADVISOR_STOCK_COMPOSITE_MIN), at most ADVISOR_STOCK_DESTINATIONS. Candidates still to debate are listed in `to_debate`.
4. Options by row: down_confident -> exit and split / sell half and move / keep with an ATR stop; weak -> keep / trim to the cap / move a small part
   to the least-correlated candidate; up_confident -> keep / add up to the cap (and trim when the stock is over its cap). A rule breach adds a full
   exit in the other rows. A full sale needs a confident, faithful "down" or a rule breach (do no harm).
5. Each option: trades in whole lots with fees, weights before and after, the portfolio's risk against the band (an option that buys and lands
   above the band is retried once with its buys scaled down, D49's rule), the 80 % range and the chance of a loss over the horizon, the debate and
   scorecard ids and the evidence depth of every stock involved.
6. The recommended option (Q2_RECOMMEND) and the advice counterfactual: the same with the stock's debate removed and flipped.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import Counter
from typing import Mapping

import numpy as np
import pandas as pd

from app.advisor.data import AdvisorData
from app.advisor.riskband import band_for, band_label, limits_for_level
from app.advisor.scorecard import rank
from app.advisor.starter import SCREEN_RULES, SETTINGS_PREFIXES, _paisa, _Planner, _pkr, _r, debate_problem
from app.advisor.starter_schemas import HORIZON_TEXT, DebateView, Outcomes, StarterRequest, TraceEntry
from app.advisor.stock_schemas import (OPTION_TITLE, ROW_TEXT, BandRetry, Candidate, Counterfactual, CounterfactualCase, HoldingValue, Option,
                                       OptionRisk, Position, Row, STOCK_RULES, StockDebate, StockInputError, StockPlan, StockRequest, StopInfo, Trade)
from app.advisor.weights import ann_vol, max_drawdown
from app.core.config import Settings
from app.portfolio.fees import NOT_MODELLED_TAX, fees, side_pct
from app.portfolio.simulate import simulate
from app.portfolio.sizing import round_down_to_lot, trim_to_cap

CASH = "CASH"
ROW_OPTIONS: dict[str, tuple[str, ...]] = {"down_confident": ("exit_split", "sell_half_move", "keep_stop"),
                                           "weak": ("keep", "trim_to_cap", "move_to_candidate"),
                                           "up_confident": ("keep", "add_to_cap")}
FULL_SALE = ("exit_split", "exit_breach")
RETRY_STEPS = tuple(round(1 - 0.05 * i, 2) for i in range(1, 20))      # 0.95, 0.90 ... 0.05: the buys scaled down in 5 % steps (Q2_BAND_RETRY)


def row_of(v: DebateView | None, s: Settings) -> tuple[Row, str]:
    """The row of the rules table for the stock's debate view, and why."""
    if v is None:
        return "weak", "the stock has no debate yet"
    thr = s.advisor_stock_composite_min
    bits = []
    if v.contested:
        bits.append("the debate is contested")
    if v.abstained:
        bits.append("the debate abstained")
    if v.composite is None:
        bits.append("the debate has no faithfulness composite (counted as below the threshold)")
    elif v.composite < thr:
        bits.append(f"faithfulness composite {v.composite:.2f} is below {thr:g}")
    if bits:
        return "weak", "; ".join(bits)
    if v.direction in ("hold", "flat"):
        return "weak", "the debate says hold"
    need = s.sell_confidence_min if v.direction == "down" else s.buy_confidence_min
    if v.confidence is None or v.confidence < need:
        conf = "unknown" if v.confidence is None else f"{v.confidence:.2f}"
        return "weak", f"the debate says {v.direction} but its confidence {conf} is below {need:g}"
    return ("down_confident" if v.direction == "down" else "up_confident"), (
        f"the debate says {v.direction} with confidence {v.confidence:.2f} (at least {need:g}), composite {v.composite:.2f} (at least {thr:g}), "
        f"not contested, not abstained")


def flipped(v: DebateView) -> DebateView:
    """The same view with its direction flipped (up <-> down); a hold or flat view has no opposite and is returned unchanged."""
    d = {"up": "down", "down": "up"}.get(v.direction, v.direction)
    return v.model_copy(update={"direction": d})


def full_sale_allowed(row: Row, breaches: list[str]) -> bool:
    """Do no harm (Q2_FULL_SALE_GUARD): a full sale needs a confident, faithful down, or a rule breach."""
    return row == "down_confident" or bool(breaches)


class _Advisor:
    """One question at one risk level and goal. Holds nothing between calls; the ScoreBook and the AsOfView are shared (AdvisorData caches them)."""

    def __init__(self, req: StockRequest, data: AdvisorData, views: Mapping[str, DebateView], s: Settings, memo: dict):
        self.req, self.data, self.views, self.s, self.memo = req, data, views, s, memo
        self.level, self.goal = req.risk_level, req.goal
        self.risk = limits_for_level(self.level, self.goal)
        self.book = data.scorebook(req.as_of)
        self.view = data.as_of_view(req.as_of)
        self.ranking = rank(self.book, self.level, self.goal, s)
        self.fit = {e.ticker: e.overall for e in self.ranking.entries}
        self.L = s.history_lookback_days
        self.d = req.as_of.isoformat()
        self.src = data.market.name
        self.trace: list[TraceEntry] = []
        self.notes: list[str] = []
        self.X = req.ticker

    def t(self, rule: str, text: str, tickers: list[str] | None = None) -> None:
        self.trace.append(TraceEntry(rule=rule, text=text, tickers=tickers or []))

    # --- step 1: holdings and the position ------------------------------------------------------------------------------------------------
    def last_close(self, t: str) -> tuple[float, object] | None:
        f = self.view.frame(t)
        if f is None or not len(f):
            return None
        return float(f["close"].iloc[-1]), f["date"].iloc[-1]

    def value_holdings(self) -> None:
        self.shares: dict[str, int] = {}
        self.price: dict[str, float] = {}
        self.pdate: dict[str, object] = {}
        self.lot: dict[str, int] = {}
        self.avg: dict[str, float] = {}
        for h in self.req.holdings:
            lc = self.last_close(h.ticker)
            if lc is None:
                raise StockInputError(f"holding {h.ticker} has no price on or before {self.d} in {self.src}; it cannot be valued, so the "
                                      f"portfolio's weights would be wrong. Remove it or pick another date")
            lot = self.data.lot_size(h.ticker).shares
            self.lot[h.ticker], self.price[h.ticker], self.pdate[h.ticker] = lot, lc[0], lc[1]
            self.avg[h.ticker] = h.avg_cost_pkr
            if h.lots > 0:
                self.shares[h.ticker] = h.lots * lot
        lc = self.last_close(self.X)
        if lc is None:
            raise StockInputError(f"{self.X} has no price on or before {self.d} in {self.src}; nothing to advise on")
        self.lot.setdefault(self.X, self.data.lot_size(self.X).shares)
        self.price.setdefault(self.X, lc[0])
        self.pdate.setdefault(self.X, lc[1])
        self.cash_p = _paisa(self.req.cash_pkr) + _paisa(self.req.new_cash_pkr)
        self.equity_p = self.cash_p + sum(_paisa(n * self.price[t]) for t, n in self.shares.items())
        self.E = _pkr(self.equity_p)
        stale = [t for t in self.shares if self.pdate[t] != self.req.as_of]
        self.t("Q2_HOLDINGS", f"{len(self.shares)} holding(s) with lots valued at their last close on or before {self.d} ({self.src}); equity PKR "
                              f"{self.E:,.2f} = cash PKR {self.req.cash_pkr:,.2f} + new cash PKR {self.req.new_cash_pkr:,.2f} + holdings"
                              + (f"; stale (no price on {self.d}): {', '.join(sorted(stale))}" if stale else "") + ".", sorted(self.shares))
        if stale:
            self.notes.append(f"Valued at an older close (no price on {self.d}): " + ", ".join(f"{t} ({self.pdate[t]})" for t in sorted(stale)) + ".")
        sreq = StarterRequest(amount_pkr=max(self.E, 0.01), risk_level=self.level, goal=self.goal, horizon=self.req.horizon,
                              experience="intermediate", as_of=self.req.as_of)
        self.pl = _Planner(sreq, self.level, self.data, {}, self.s, self.book, self.view)   # reused: the screens, correlations, minimum variance

    def holding_values(self) -> list[HoldingValue]:
        out = []
        for h in self.req.holdings:
            t = h.ticker
            sh = self.shares.get(t, 0)
            v = _pkr(_paisa(sh * self.price[t]))
            gain = (self.price[t] - h.avg_cost_pkr) * sh
            out.append(HoldingValue(ticker=t, lots=h.lots, shares=sh, price_pkr=self.price[t], price_date=self.pdate[t], price_source=self.src,
                                    stale=self.pdate[t] != self.req.as_of, value_pkr=v, weight=_r(v / self.E, 6) if self.E > 0 else 0.0,
                                    avg_cost_pkr=h.avg_cost_pkr, unrealised_pkr=_r(gain, 2),
                                    unrealised_pct=_r(100 * (self.price[t] / h.avg_cost_pkr - 1), 2),
                                    scorecard_id=self.book.item_id(t) if t in self.book.metrics else None,
                                    fit_score=_r(self.fit[t], 2) if self.fit.get(t) is not None else None))
        return out

    def others(self) -> list[str]:
        return sorted(t for t in self.shares if t != self.X)

    def position(self) -> Position:
        X, st = self.X, self.view.state(self.X, self.L)
        sh = self.shares.get(X, 0)
        value = _pkr(_paisa(sh * self.price[X]))
        w = value / self.E if self.E > 0 else 0.0
        corr = [c for c in (self.pl.corr(X, o) for o in self.others()) if c is not None]
        self.breaches: list[str] = []
        if sh > 0 and st.fresh:
            mv = st.median_value_20
            if mv is None or mv < self.risk.min_liquidity_pkr:
                self.breaches.append(f"{X}'s 20-day median traded value {'is unknown' if mv is None else f'PKR {mv:,.0f}'} to {self.d} is below the "
                                     f"{self.level} minimum of PKR {self.risk.min_liquidity_pkr:,.0f} (app/portfolio/risk.py)")
        self.state_x = st
        avg = self.avg.get(X)
        info = self.data.universe.get(X)
        p = Position(ticker=X, name=info.company_name if info else X, held=sh > 0, lots=sh // self.lot[X], shares=sh, price_pkr=self.price[X],
                     price_date=self.pdate[X], price_source=self.src, traded_on_as_of=st.fresh, value_pkr=value, weight=_r(w, 6),
                     cap=self.risk.max_weight, over_cap=w > self.risk.max_weight + 1e-9, avg_cost_pkr=avg if sh else None,
                     unrealised_pkr=_r((self.price[X] - avg) * sh, 2) if sh and avg else None,
                     unrealised_pct=_r(100 * (self.price[X] / avg - 1), 2) if sh and avg else None,
                     max_corr_with_holdings=_r(max(corr), 4) if corr else None, breaches=list(self.breaches),
                     scorecard_id=self.book.item_id(X) if X in self.book.metrics else None,
                     fit_score=_r(self.fit[X], 2) if self.fit.get(X) is not None else None,
                     evidence_depth=self.data.evidence_depth(X, self.req.as_of).depth, can_debate=self.data.can_debate(X),
                     atr_14_pkr=_r(st.atr_14, 4) if st.atr_14 is not None else None, median_value_20_pkr=st.median_value_20)
        self.t("Q2_POSITION", f"{X}: {p.lots} lot(s), PKR {value:,.2f} = {w:.2%} of equity at the close of {p.price_date} (cap {self.risk.max_weight:.0%} "
                              f"at {self.level}{', OVER the cap' if p.over_cap else ''})"
                              + (f"; unrealised {p.unrealised_pct:+.2f} % vs the average cost" if p.unrealised_pct is not None else "")
                              + (f"; highest correlation with another holding {max(corr):.2f}" if corr else "") + ".", [X])
        if not st.fresh:
            self.notes.append(f"{X} has no price on {self.d} (last {self.pdate[X]}): no trade in {X} can be priced, so only options without a "
                              f"trade in it are available.")
        if self.breaches:
            self.t("Q2_BREACH", "; ".join(self.breaches) + ".", [X])
        if X not in self.book.metrics:
            self.notes.append(f"{X} is not in the scoring universe on {self.d} ({self.book.excluded.get(X, 'no prices')}); it has no fit score.")
        return p

    # --- step 3: candidates ----------------------------------------------------------------------------------------------------------------
    def candidates(self) -> tuple[list[Candidate], list[dict], dict[str, int], list[str], list[str]]:
        """(candidates looked at, correlation skips, exclusion counts, destinations offered, destinations still to debate)."""
        s = self.s
        held = set(self.shares) | {self.X}
        corr_with = sorted(self.shares)                       # every holding with lots (the stock included when held)
        excl: Counter = Counter()
        skips: list[dict] = []
        pool = []
        mc = self.risk.max_correlation
        for e in self.ranking.entries:
            t = e.ticker
            if t in held:
                excl["Q2_CAND_HELD"] += 1
                continue
            hits = self.pl.screens(t, self.view.state(t, self.L))
            if hits:
                excl[hits[0][0]] += 1
                continue
            if not e.passed or e.overall is None:
                excl["R1_GOAL_FILTER"] += 1
                continue
            if s.advisor_stock_debatable_first and not self.data.can_debate(t):
                excl["Q2_CAND_DEBATABLE"] += 1
                continue
            bad, worst = None, None
            for h in corr_with:
                c = self.pl.corr(t, h)
                if c is None:
                    bad = f"its correlation with {h} is unknown (fewer than {s.advisor_starter_min_joint_days} common return days in the last {self.L} to {self.d})"
                    break
                worst = c if worst is None else max(worst, c)
                if c > mc:
                    bad = f"daily-return correlation with {h} is {c:.2f} over the last {self.L} trading days to {self.d}, above {mc:g}"
                    break
            if bad:
                excl["Q2_CAND_CORRELATION"] += 1
                skips.append({"ticker": t, "rule": "Q2_CAND_CORRELATION", "reason": bad})
                continue
            pool.append((e, worst))
            px, pd_ = self.last_close(t)                       # the screens passed, so it has a price on as_of
            self.price.setdefault(t, px)
            self.pdate.setdefault(t, pd_)
            self.lot.setdefault(t, self.data.lot_size(t).shares)
            if len(pool) >= s.advisor_stock_candidates:
                break
        for rule in SCREEN_RULES:
            if excl.get(rule):
                self.t(rule, f"{STOCK_RULES[rule]}: {excl[rule]} candidate(s) removed on {self.d}.")
        self.t("Q2_CAND_HELD", f"{excl.get('Q2_CAND_HELD', 0)} stock(s) left out because they are the stock asked about or already held.")
        self.t("Q2_CAND_CORRELATION", f"correlation limit {mc:g} ({self.level}) with every holding on the last {self.L} trading days to {self.d}: "
                                      f"{len(skips)} candidate(s) skipped.", [x["ticker"] for x in skips])
        self.t("Q2_CAND_TOP", f"top {len(pool)} of at most {s.advisor_stock_candidates} by the goal-weighted fit score ({self.goal}; a fit score, not a "
                              f"return forecast): {', '.join(e.ticker for e, _ in pool) or 'none'}.", [e.ticker for e, _ in pool])
        out: list[Candidate] = []
        offered, pending = [], []
        D, thr = s.advisor_stock_destinations, s.advisor_stock_composite_min
        for i, (e, worst) in enumerate(pool, start=1):
            t = e.ticker
            info = self.data.universe.get(t)
            base = dict(ticker=t, name=info.company_name if info else t, rank=i, fit_score=_r(e.overall, 2), scorecard_id=self.book.item_id(t),
                        max_corr_with_holdings=_r(worst, 4) if worst is not None else None, can_debate=self.data.can_debate(t),
                        evidence_depth=self.data.evidence_depth(t, self.req.as_of).depth)
            v = self.views.get(t)
            if not base["can_debate"]:
                out.append(Candidate(**base, status="not_debatable", reason="scored by code, not debatable (not in app/data/universe.json): never a destination"))
                continue
            if len(offered) + len(pending) >= D:
                out.append(Candidate(**base, status="not_needed", debate=v,
                                     reason=f"{D} destination(s) already offered or waiting for their debate (ADVISOR_STOCK_DESTINATIONS)"))
                continue
            if v is None:
                pending.append(t)
                out.append(Candidate(**base, status="not_debated_yet", reason="not debated yet: a destination needs a debate that passes Q2_CAND_DEBATE"))
                continue
            prob = debate_problem(v, thr)
            if prob:
                out.append(Candidate(**base, status="rejected", reason=prob, debate=v))
            else:
                offered.append(t)
                out.append(Candidate(**base, status="offered", debate=v,
                                     reason=f"its debate passed: {v.direction}, composite {v.composite:.2f} (at least {thr:g}), not contested, not abstained"))
        self.t("Q2_CAND_DEBATABLE", f"debatable among them: {', '.join(c.ticker for c in out if c.can_debate) or 'none'}; not debatable (never a "
                                    f"destination): {', '.join(c.ticker for c in out if not c.can_debate) or 'none'}.")
        self.t("Q2_CAND_DEBATE", f"offered: {', '.join(offered) or 'none'}; waiting for a debate: {', '.join(pending) or 'none'}; rejected: "
                                 + (", ".join(f"{c.ticker} ({c.reason})" for c in out if c.status == "rejected") or "none") + ".", offered + pending)
        return out, skips, dict(excl), offered, pending

    # --- step 4 and 5: options -------------------------------------------------------------------------------------------------------------
    def buy_shares(self, t: str, budget_p: int) -> int:
        price, lot = self.price[t], self.lot[t]
        shares = round_down_to_lot(_pkr(budget_p) / (price * (1 + side_pct("buy", price, self.s) / 100)), lot)
        while shares > 0:
            if _paisa(shares * price) + _paisa(fees("buy", shares, price, self.s).total_pkr) <= budget_p:
                break
            shares -= lot
        return max(shares, 0)

    def trade(self, t: str, side: str, shares: int) -> Trade:
        price = self.price[t]
        f = fees(side, shares, price, self.s)
        v = _paisa(shares * price)
        eff = v - _paisa(f.total_pkr) if side == "sell" else -(v + _paisa(f.total_pkr))
        return Trade(ticker=t, side=side, lots=shares // self.lot[t], shares=shares, price_pkr=price, price_date=self.pdate[t], price_source=self.src,
                     value_pkr=_pkr(v), fees=f, cash_effect_pkr=_pkr(eff))

    def dest_cap_p(self, t: str) -> int:
        """Most a destination may receive: the weight cap of equity (it is not held), and the order-size limit of its traded value."""
        cap = self.risk.max_weight * self.E
        mv = self.view.state(t, self.L).median_value_20
        if mv is not None:
            cap = min(cap, self.s.liquidity_max_share * mv)
        return int(math.floor(_paisa(cap)))

    def split(self, dests: list[str]) -> tuple[dict[str, float], str]:
        """Proportions between destinations: minimum variance on their joint daily returns (inverse volatility when unstable), the starter's code."""
        if len(dests) == 1:
            return {dests[0]: 1.0}, "one destination: all of it"
        r = self.view.daily_returns(dests, self.L)
        w, text, _ = self.pl._min_variance(r, dests, 1.0)
        return {t: float(x) for t, x in zip(dests, w)}, text

    def evaluate(self, kind: str, trades: list[Trade]) -> dict:
        """The portfolio after the trades: cash, weights, risk vs the band, outcomes, fit. Memoised on the trades (counterfactual rebuilds reuse it)."""
        key = (self.req.model_dump_json(), tuple((x.ticker, x.side, x.shares) for x in trades))
        if key in self.memo:
            return self.memo[key]
        shares = dict(self.shares)
        cash_p = self.cash_p
        fees_p = 0
        for x in trades:
            shares[x.ticker] = shares.get(x.ticker, 0) + (x.shares if x.side == "buy" else -x.shares)
            cash_p += _paisa(x.cash_effect_pkr)
            fees_p += _paisa(x.fees.total_pkr)
        shares = {t: n for t, n in shares.items() if n > 0}
        values = {t: _pkr(_paisa(n * self.price[t])) for t, n in shares.items()}
        e_after = _pkr(cash_p) + sum(values.values())
        before = {t: _r(_pkr(_paisa(n * self.price[t])) / self.E, 6) for t, n in sorted(self.shares.items())}
        before[CASH] = _r(_pkr(self.cash_p) / self.E, 6)
        after = {t: _r(v / e_after, 6) for t, v in sorted(values.items())} if e_after > 0 else {}
        after[CASH] = _r(_pkr(cash_p) / e_after, 6) if e_after > 0 else 1.0
        risk, note, r = self.risk_of(values, e_after)
        out = {"cash_after_p": cash_p, "fees_p": fees_p, "before": before, "after": after, "risk": risk, "risk_note": note,
               "outcomes": self.outcomes(values, r, fees_p) if risk is not None else None,
               "fit_after": self.fit_of(values), "x_value_after": values.get(self.X, 0.0)}
        self.memo[key] = out
        return out

    def risk_of(self, values: dict[str, float], equity: float) -> tuple[OptionRisk | None, str | None, pd.DataFrame]:
        tickers = sorted(values)
        if not tickers or equity <= 0:
            return None, "no stock is held after this option: the portfolio is all cash", pd.DataFrame()
        r = self.view.daily_returns(tickers, self.L)
        if len(r) < self.s.advisor_starter_min_joint_days or any(t not in r for t in tickers):
            return None, (f"only {len(r)} joint daily returns of the holdings to {self.d} (at least {self.s.advisor_starter_min_joint_days} needed); "
                          f"the risk band cannot be judged"), r
        w = np.array([values[t] / equity for t in tickers])
        pr = r[tickers].to_numpy(dtype=float) @ w
        vol, dd = ann_vol(pr), max_drawdown(pr)
        band = band_label(vol, dd, self.level, self.goal, self.s)
        return OptionRisk(volatility_pct=_r(vol, 2), worst_drawdown_1y_pct=_r(dd, 2), days=len(r), first_date=r.index[0], last_date=r.index[-1],
                          source=f"computed from {self.src}", band=band.as_dict()), None, r

    def outcomes(self, values: dict[str, float], r: pd.DataFrame, fees_p: int) -> Outcomes | None:
        want = self.s.advisor_starter_horizon_days[self.req.horizon]
        h = min(want, len(r))
        exit_pct = {t: side_pct("sell", self.price[t], self.s) for t in values}
        try:
            sim = simulate(r, values, self.E, self.E, h, draws=self.s.advisor_starter_sim_draws, block=self.s.sim_block_days, seed=self.s.sim_seed,
                           fees_now_pkr=_pkr(fees_p), exit_fee_pct=exit_pct, target_pct=0.0, max_loss_per_day_pct=0.0)
        except ValueError:
            return None
        if sim is None:
            return None
        note = (f"block bootstrap of the holdings' joint daily returns after this option (blocks of {self.s.sim_block_days} days, seed "
                f"{self.s.sim_seed}); a resampling of history, not a forecast; P&L of the whole portfolio (cash earns nothing) as a share of equity "
                f"before the trades, after today's fees and the selling fees of every holding at the end; capital-gains tax not included")
        if self.req.horizon != "under_1y" or h < want:
            note += (f"; the horizon is {HORIZON_TEXT[self.req.horizon]}, but {h} trading days are simulated (the history used is {self.L} days)")
        return Outcomes(horizon=self.req.horizon, days_requested=want, days_simulated=h, draws=sim.n_draws, block_days=sim.block_days, seed=sim.seed,
                        history_rows=sim.n_rows, first_date=r.index[0], last_date=r.index[-1], mean_pct=_r(sim.mean_pct, 2),
                        median_pct=_r(sim.median_pct, 2), p10_pct=_r(sim.p10_pct, 2), p90_pct=_r(sim.p90_pct, 2), share_loss=_r(sim.share_loss, 4),
                        source=f"computed from {self.src}", note=note)

    def fit_of(self, values: dict[str, float]) -> float | None:
        scored = {t: v for t, v in values.items() if self.fit.get(t) is not None}
        tot = sum(scored.values())
        return _r(sum(v * self.fit[t] for t, v in scored.items()) / tot, 2) if tot > 0 else None

    def option(self, kind: str, row: Row, trades: list[Trade] | None, why: str, rules: list[str], dests: list[str] | None = None,
               not_available: str | None = None, stop: StopInfo | None = None, pending: list[str] | None = None) -> Option:
        dests = dests or []
        involved = [self.X] + [d for d in dests if d != self.X]
        base = dict(id=f"opt-{kind}", kind=kind, title=OPTION_TITLE[kind], row=row, why=why, rules=rules,
                    scorecard_ids=[self.book.item_id(t) for t in involved if t in self.book.metrics],
                    debate_ids=[v.run_id for t in involved if (v := self.views.get(t)) is not None and v.run_id],
                    evidence_depth={t: self.data.evidence_depth(t, self.req.as_of).depth for t in involved})
        if not_available is not None:
            return Option(**base, available=False, not_available_reason=not_available)
        ev = self.evaluate(kind, trades or [])
        o = Option(**base, available=True, waiting_for=[d for d in dests if d in (pending or [])], trades=trades or [],
                   fees_pkr=_pkr(ev["fees_p"]), turnover_pkr=_r(sum(x.value_pkr for x in trades or []), 2), cash_after_pkr=_pkr(ev["cash_after_p"]),
                   weights_before=ev["before"], weights_after=ev["after"], risk=ev["risk"], risk_note=ev["risk_note"],
                   band_label=ev["risk"].band["label"] if ev["risk"] is not None else None, outcomes=ev["outcomes"],
                   chance_of_loss=ev["outcomes"].share_loss if ev["outcomes"] is not None else None, fit_after=ev["fit_after"],
                   leaves_cap_breach=ev["x_value_after"] > self.risk.max_weight * self.E + 0.5, stop=stop)
        if o.waiting_for:
            o.why += f" Waiting for the full check of {', '.join(o.waiting_for)}: not recommended until its debate passes."
        return o

    def sell_into(self, kind: str, row: Row, sell_shares: int, dests: list[str], pending: list[str], why: str, rules: list[str],
                  to_cash_ok: bool) -> Option:
        """Sell `sell_shares` of the stock and put the proceeds (net of fees) into `dests` (minimum-variance proportions, each capped); the rest
        stays in cash. Only the proceeds are invested (Q2_REINVEST_ONLY_PROCEEDS). An option that lands above the band is retried with its buys
        scaled down (Q2_BAND_RETRY)."""
        X = self.X
        sell = self.trade(X, "sell", sell_shares)
        proceeds_p = _paisa(sell.cash_effect_pkr)
        if not dests:
            if not to_cash_ok:
                return self.option(kind, row, None, why, rules, not_available="no candidate passed every screen and the correlation check")
            return self.option(kind, row, [sell], why + " No candidate is available, so the money stays in cash.", rules)
        props, method = self.split(dests)

        def build(k: float) -> list[Trade]:
            out = [sell]
            for t in dests:
                budget = min(int(math.floor(proceeds_p * props[t] * k)), self.dest_cap_p(t))
                n = self.buy_shares(t, budget)
                if n > 0:
                    out.append(self.trade(t, "buy", n))
            return out

        trades = build(1.0)
        text = why + (f" Proportions: {method}." if len(dests) > 1 else "")
        o = self.option(kind, row, trades, text, rules, dests, pending=pending)
        return self.retry(o, kind, row, build, text, rules, dests, pending)

    def retry(self, o: Option, kind: str, row: Row, build, text: str, rules: list[str], dests: list[str], pending: list[str]) -> Option:
        """Q2_BAND_RETRY (D49's rule for an option): above the band -> the buys scaled down in 5 % steps, the largest scale that is no longer above
        and still buys at least one lot of each destination; otherwise the option stays above (shown greyed, never recommended)."""
        if o.band_label != "above" or not any(x.side == "buy" for x in o.trades):
            return o
        band = band_for(self.level, self.goal, self.s)
        share = self.s.advisor_starter_vol_retry_share
        for k in RETRY_STEPS:
            trades = build(k)
            bought = {x.ticker for x in trades if x.side == "buy"}
            if bought != {x.ticker for x in o.trades if x.side == "buy"}:
                break
            alt = self.option(kind, row, trades, text, rules, dests, pending=pending)
            if alt.risk is not None and alt.risk.volatility_pct <= share * band.vol_high + 1e-9 and \
                    alt.risk.worst_drawdown_1y_pct <= share * band.drawdown_high + 1e-9:
                note = (f"retried once: the buys scaled to {k:.0%} of the first sizes to aim at {share:.0%} of the {self.level} {self.goal} band's "
                        f"upper edges ({share * band.vol_high:.2f} % volatility, {share * band.drawdown_high:.2f} % worst drawdown); the rest stays "
                        f"in cash; now {alt.band_label} the band")
                alt.band_retry = BandRetry(used=True, scale=k, before_label="above", after_label=alt.band_label, reason=note)
                alt.rules = alt.rules + ["Q2_BAND_RETRY"]
                alt.why += f" {note[0].upper()}{note[1:]}."
                return alt
        o.band_retry = BandRetry(used=False, scale=1.0, before_label="above", after_label="above",
                                 reason="no smaller size of the buys brings the portfolio inside the band while buying at least one lot of each "
                                        "destination; shown greyed, never recommended")
        o.rules = o.rules + ["Q2_BAND_RETRY"]
        return o

    def options(self, row: Row, offered: list[str], pending: list[str], cands: list[Candidate]) -> list[Option]:
        X, s = self.X, self.s
        held = self.shares.get(X, 0)
        lot = self.lot[X]
        fresh = self.state_x.fresh
        dests = (offered + pending)[:s.advisor_stock_destinations]
        not_held = f"you do not hold {X}"
        no_price = f"{X} has no price on {self.d}, so a trade in it cannot be priced"
        x_w = held * self.price[X] / self.E if self.E > 0 else 0.0
        cap = self.risk.max_weight
        kinds = list(ROW_OPTIONS[row])
        if row == "up_confident" and x_w > cap + 1e-9:
            kinds.insert(1, "trim_to_cap")                    # an over-cap position is a rule breach of the level's weight cap (D50 interpretation)
        if self.breaches and row != "down_confident":
            kinds.append("exit_breach")
        out: list[Option] = []
        for kind in kinds:
            rules = {"exit_split": ["Q2_DEBATE_ROW", "Q2_FULL_SALE_GUARD", "Q2_EXIT_SPLIT", "Q2_REINVEST_ONLY_PROCEEDS", "Q2_LOTS_FEES"],
                     "exit_breach": ["Q2_BREACH", "Q2_FULL_SALE_GUARD", "Q2_EXIT_BREACH", "Q2_REINVEST_ONLY_PROCEEDS", "Q2_LOTS_FEES"],
                     "sell_half_move": ["Q2_DEBATE_ROW", "Q2_SELL_HALF", "Q2_REINVEST_ONLY_PROCEEDS", "Q2_LOTS_FEES"],
                     "keep_stop": ["Q2_DEBATE_ROW", "Q2_KEEP_STOP"], "keep": ["Q2_DEBATE_ROW", "Q2_KEEP"],
                     "trim_to_cap": ["Q2_DEBATE_ROW", "Q2_TRIM", "Q2_LOTS_FEES"],
                     "move_to_candidate": ["Q2_DEBATE_ROW", "Q2_MOVE", "Q2_REINVEST_ONLY_PROCEEDS", "Q2_LOTS_FEES"],
                     "add_to_cap": ["Q2_DEBATE_ROW", "Q2_ADD", "Q2_LOTS_FEES"]}[kind] + ["Q2_BAND", "Q2_OUTCOMES"]
            needs_held = kind not in ("keep", "add_to_cap")
            if needs_held and not held:
                out.append(self.option(kind, row, None, "", rules, not_available=not_held))
                continue
            if kind in FULL_SALE and not full_sale_allowed(row, self.breaches):      # never reached by construction; kept as the guard
                out.append(self.option(kind, row, None, "", rules, not_available="a full sale needs a confident, faithful 'down' or a rule breach"))
                continue
            if kind not in ("keep", "keep_stop") and not fresh:
                out.append(self.option(kind, row, None, "", rules, not_available=no_price))
                continue
            if kind == "keep":
                why = (f"No trade. {ROW_TEXT[row][0].upper()}{ROW_TEXT[row][1:]}." if held else
                       f"No trade: you do not hold {X}, and nothing is bought ({ROW_TEXT[row]}).")
                out.append(self.option(kind, row, [], why, rules))
            elif kind == "keep_stop":
                atr = self.state_x.atr_14
                if atr is None or not fresh:
                    out.append(self.option(kind, row, None, "", rules, not_available=f"no ATR(14) for {X} on {self.d}"))
                    continue
                m = self.risk.stop_atr_mult
                stop_px = self.price[X] - m * atr
                info = StopInfo(stop_price_pkr=_r(max(stop_px, 0.01), 2), atr_14_pkr=_r(atr, 4), atr_mult=m, distance_pct=_r(100 * m * atr / self.price[X], 2),
                                price_date=self.pdate[X], source=f"computed from {self.src}",
                                note=f"a stop is a plan, not an order: sell if {X} closes below PKR {max(stop_px, 0.01):,.2f}; a gap or a limit-down day "
                                     f"can fill below it")
                out.append(self.option(kind, row, [], f"No trade now; keep {X} with a stop at PKR {info.stop_price_pkr:,.2f} ({m:g} x ATR(14) "
                                                      f"PKR {atr:,.2f} below the close of {self.d}, {info.distance_pct:.2f} %).", rules, stop=info))
            elif kind in FULL_SALE:
                why = (f"Sell all {held} share(s) of {X} ({ROW_TEXT['down_confident']})." if kind == "exit_split" else
                       f"Sell all {held} share(s) of {X}: {self.breaches[0]}.")
                out.append(self.sell_into(kind, row, held, dests[:s.advisor_stock_destinations], pending, why, rules, to_cash_ok=True))
            elif kind == "sell_half_move":
                half = (held // lot // 2) * lot
                if half <= 0:
                    out.append(self.option(kind, row, None, "", rules, not_available=f"one lot of {X} cannot be halved"))
                    continue
                out.append(self.sell_into(kind, row, half, dests[:1], pending, f"Sell {half} of {held} share(s) of {X} and move the money to the best "
                                                                                 f"candidate.", rules, to_cash_ok=False))
            elif kind == "trim_to_cap":
                n = trim_to_cap(quantity=held, price=self.price[X], equity=self.E, risk=self.risk, lot=lot)
                if n <= 0:
                    out.append(self.option(kind, row, None, "", rules, not_available=f"{X} is {x_w:.2%} of equity, within the {cap:.0%} cap"))
                    continue
                out.append(self.option(kind, row, [self.trade(X, "sell", n)], f"Sell {n} share(s) of {X} so it is at most {cap:.0%} of equity (it is "
                                                                              f"{x_w:.2%}); the money stays in cash.", rules))
            elif kind == "move_to_candidate":
                ranked = sorted(dests, key=lambda t: (next((c.max_corr_with_holdings for c in cands if c.ticker == t), None) or 0.0, t))
                share = s.advisor_stock_move_share
                n = round_down_to_lot(held * share, lot)
                if not ranked:
                    out.append(self.option(kind, row, None, "", rules, not_available="no candidate passed every screen and the correlation check"))
                    continue
                if n <= 0:
                    out.append(self.option(kind, row, None, "", rules, not_available=f"{share:.0%} of {held} share(s) is less than one lot"))
                    continue
                out.append(self.sell_into(kind, row, n, ranked[:1], pending, f"Sell {n} of {held} share(s) of {X} ({share:.0%}) and move the money to "
                                                                              f"{ranked[0]}, the candidate least correlated with your holdings.",
                                          rules, to_cash_ok=False))
            elif kind == "add_to_cap":
                room = cap * self.E - held * self.price[X]
                avail = _pkr(self.cash_p) - self.risk.cash_reserve * self.E
                mv = self.state_x.median_value_20
                liq = s.liquidity_max_share * mv if mv is not None else 0.0
                budget = min(room, avail, liq)
                if room <= 0:
                    out.append(self.option(kind, row, None, "", rules, not_available=f"{X} is already at or above the {cap:.0%} cap"))
                    continue
                if avail <= 0:
                    out.append(self.option(kind, row, None, "", rules, not_available=f"no cash above the {self.risk.cash_reserve:.0%} reserve "
                                                                                     f"(cash and new cash PKR {_pkr(self.cash_p):,.2f})"))
                    continue
                n = self.buy_shares(X, int(math.floor(_paisa(budget))))
                if n <= 0:
                    out.append(self.option(kind, row, None, "", rules, not_available=f"one lot of {X} does not fit the PKR {budget:,.2f} available"))
                    continue
                binding = min((("the weight cap", room), ("cash above the reserve", avail), ("the order-size limit", liq)), key=lambda x: x[1])[0]

                def build(k: float, _n=n, _b=budget) -> list[Trade]:
                    m = self.buy_shares(X, int(math.floor(_paisa(_b * k)))) if k < 1 else _n
                    return [self.trade(X, "buy", m)] if m > 0 else []

                text = f"Buy {n} share(s) of {X} with cash and new cash, up to {binding} (cap {cap:.0%} of equity, reserve {self.risk.cash_reserve:.0%} kept)."
                o = self.option(kind, row, build(1.0), text, rules)
                out.append(self.retry(o, kind, row, build, text, rules, [], []))
        if not any(o.available for o in out):
            out.append(self.option("keep", row, [], f"No trade: none of the options of this row can be made ({X}).", ["Q2_DEBATE_ROW", "Q2_KEEP",
                                                                                                                      "Q2_BAND", "Q2_OUTCOMES"]))
        return out

    # --- step 6: the recommendation -----------------------------------------------------------------------------------------------------------
    def recommend(self, opts: list[Option]) -> tuple[str | None, str]:
        ok = [o for o in opts if o.available and not o.waiting_for and o.band_label != "above"]
        if not ok:
            why = "No option can be recommended: every available option is waiting for a debate or is above your risk band."
            measured = [o for o in opts if o.available and o.risk is not None]
            if measured and all(o.band_label == "above" for o in measured):
                low = min(measured, key=lambda o: (o.risk.volatility_pct, o.risk.worst_drawdown_1y_pct, o.turnover_pkr))
                why += (f" Every option leaves the portfolio above the band; the lowest risk is '{low.title}' (volatility "
                        f"{low.risk.volatility_pct:.2f} %, worst drawdown {low.risk.worst_drawdown_1y_pct:.2f} %), shown for comparison, not as advice.")
            self.t("Q2_RECOMMEND", why, [self.X])
            return None, why
        order = {o.id: i for i, o in enumerate(opts)}
        best = min(ok, key=lambda o: (o.leaves_cap_breach, -(o.fit_after if o.fit_after is not None else -1.0), o.turnover_pkr, order[o.id]))
        others = [o.kind for o in opts if o.available and o.id != best.id]
        greyed = [o.kind for o in opts if o.available and o.band_label == "above"]
        waiting = [o.kind for o in opts if o.available and o.waiting_for]
        why = (f"{best.title}: of the options you can take now that are not above your risk band, it "
               + ("is the only one" if len(ok) == 1 else
                  "leaves no weight-cap breach, has the highest goal fit of the stock part"
                  + (f" ({best.fit_after:.2f})" if best.fit_after is not None else "") + " and, on a tie, the smallest turnover")
               + ". All options are shown; this is a ranking by rules, not a forecast.")
        if greyed:
            why += f" Above your risk band (greyed): {', '.join(greyed)}."
        if waiting:
            why += f" Waiting for a debate: {', '.join(waiting)}."
        best.recommended = True
        self.t("Q2_RECOMMEND", why, [self.X])
        return best.id, why


def _check(req: StockRequest, data: AdvisorData, views: Mapping[str, DebateView]) -> None:
    latest = data.market.latest_date()
    if latest is None:
        raise StockInputError(f"{data.market.name} has no prices")
    if req.as_of > latest:
        raise StockInputError(f"as_of {req.as_of} is after the newest price in {data.market.name} ({latest}); nothing is fetched to fill the gap")
    if not data.market.has_day(req.as_of):
        raise StockInputError(f"{req.as_of} is not a trading day in {data.market.name} (no stock has a price on it); pick a trading day")
    for t, v in views.items():
        if v.as_of is not None and v.as_of > req.as_of:
            raise StockInputError(f"the debate view for {t} is dated {v.as_of}, after as_of {req.as_of} (look-ahead)")


def stock_plan_id(req: StockRequest, views: Mapping[str, DebateView], price_source: str, s: Settings) -> str:
    cfg = {k: v for k, v in s.model_dump(mode="json").items() if k.startswith(SETTINGS_PREFIXES) or k in ("buy_confidence_min", "sell_confidence_min")}
    body = {"request": req.model_dump(mode="json"), "price_source": price_source, "settings": cfg,
            "views": {t: views[t].model_dump(mode="json") for t in sorted(views)}}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()


def _build(req: StockRequest, data: AdvisorData, views: dict[str, DebateView], s: Settings, memo: dict, timings: dict | None) -> tuple[_Advisor, dict]:
    t0 = time.perf_counter()
    a = _Advisor(req, data, views, s, memo)
    a.value_holdings()
    pos = a.position()
    row, row_why = row_of(views.get(req.ticker), s)
    if not pos.can_debate:
        row_why += f"; {req.ticker} is not debatable (not in app/data/universe.json), so it can never have a debate"
    a.t("Q2_DEBATE_ROW", f"row {row}: {row_why}.", [req.ticker])
    t1 = time.perf_counter()
    cands, skips, excl, offered, pending = a.candidates()
    t2 = time.perf_counter()
    opts = a.options(row, offered, pending, cands)
    rec, why = a.recommend(opts)
    t3 = time.perf_counter()
    if timings is not None:
        timings.update(position_s=round(t1 - t0, 3), candidates_s=round(t2 - t1, 3), options_s=round(t3 - t2, 3))
    return a, dict(pos=pos, row=row, row_why=row_why, cands=cands, skips=skips, excl=excl, offered=offered, pending=pending, opts=opts, rec=rec, why=why)


def build_stock(req: StockRequest, data: AdvisorData, debate_views: Mapping[str, DebateView] | None = None, settings: Settings | None = None, *,
                counterfactual: bool = True, timings: dict | None = None) -> StockPlan:
    """The options for the stock asked about. Deterministic: the same inputs give the same plan. Call it again with debate_views once the stock and
    the candidates in `to_debate` are debated. `timings` (optional) receives the seconds of each stage."""
    s = settings or data.settings
    views = {t.strip().upper(): v for t, v in (debate_views or {}).items()}
    _check(req, data, views)
    memo: dict = {}
    a, b = _build(req, data, views, s, memo, timings)
    X = req.ticker
    to_debate = ([X] if X not in views and b["pos"].can_debate else []) + list(b["pending"])
    cf = None
    if counterfactual:
        t0 = time.perf_counter()
        cf = _counterfactual(req, data, views, s, memo, b)
        a.t("Q2_COUNTERFACTUAL", cf.note, [X])
        if timings is not None:
            timings["counterfactual_s"] = round(time.perf_counter() - t0, 3)
    pos = b["pos"]
    lot = data.lot_size(X)
    assumptions = [f"Lot size {lot.shares} share(s) for every stock: {lot.status} ({lot.note}).",
                   "Fees: broker commission, sales tax on it, exchange / clearing charges and CVT from the FEE_* settings, rates TO CONFIRM with your "
                   "broker (app/portfolio/fees.py, D38).",
                   NOT_MODELLED_TAX,
                   "New cash is used only by 'add to the cap'; a sell-and-move option invests only the money from the sale (D50).",
                   f"Prices are the last closes on or before {a.d} from {a.src}; candidates are the tickers in that data (survivorship).",
                   f"A debate looks {s.advisor_stock_debate_horizon_days} trading days ahead from {a.d} at level {s.advisor_stock_debate_level}; "
                   f"your horizon is {HORIZON_TEXT[req.horizon]}, so a debate is a check of the evidence now, not a forecast for the whole horizon."]
    status = "final" if not to_debate else "preliminary"
    if to_debate:
        a.notes.append(f"Preliminary: waiting for the debate of {', '.join(to_debate)}; options that depend on it are not recommended yet.")
    fit_before = a.fit_of({t: _pkr(_paisa(n * a.price[t])) for t, n in a.shares.items()})
    return StockPlan(plan_id=stock_plan_id(req, views, a.src, s), as_of=req.as_of, ticker=X, risk_level=a.level, goal=a.goal, horizon=req.horizon,
                     price_source=a.src, status=status, final=status == "final", to_debate=to_debate, equity_pkr=a.E, cash_pkr=req.cash_pkr,
                     new_cash_pkr=req.new_cash_pkr, holdings=a.holding_values(), position=pos,
                     debate=StockDebate(view=views.get(X), row=b["row"], row_text=ROW_TEXT[b["row"]], reason=b["row_why"]),
                     candidates=b["cands"], candidate_skips=b["skips"], exclusions_count=b["excl"], options=b["opts"], recommended=b["rec"],
                     recommendation_reason=b["why"], counterfactual=cf, fit_before=fit_before, not_scored=list(a.ranking.not_scored),
                     assumptions=assumptions, notes=a.notes, trace=a.trace)


def _kind(opts: list[Option], rec: str | None) -> str | None:
    return next((o.kind for o in opts if o.id == rec), None)


def _counterfactual(req: StockRequest, data: AdvisorData, views: dict[str, DebateView], s: Settings, memo: dict, b: dict) -> Counterfactual:
    """Q2_COUNTERFACTUAL (advisor-plan section 6): the options rebuilt (no model) with the stock's debate removed, then flipped; the candidates'
    debates are unchanged. Stores whether the recommended option changes."""
    X = req.ticker
    real = _kind(b["opts"], b["rec"])
    v = views.get(X)
    cases = {}
    for case in ("removed", "flipped"):
        alt = dict(views)
        if case == "removed":
            alt.pop(X, None)
            cv = None
        else:
            cv = flipped(v) if v is not None else None
            if cv is not None:
                alt[X] = cv
        _, bb = _build(req, data, alt, s, memo, None)
        k = _kind(bb["opts"], bb["rec"])
        if v is None:
            note = f"{X} has no debate, so there is nothing to {'remove' if case == 'removed' else 'flip'}"
        elif case == "flipped" and cv.direction == v.direction:
            note = f"the debate says {v.direction}, which has no opposite; the flipped case is the same"
        else:
            note = f"with the debate {case} the row is {bb['row']} and the recommendation is {k or 'none'}"
        cases[case] = CounterfactualCase(case=case, view=cv, row=bb["row"], recommended=k, changed=k != real, note=note)
    dep = cases["removed"].changed or cases["flipped"].changed
    if v is None:
        note = f"{X} has no debate yet, so the recommendation ({real or 'none'}) does not depend on one."
    elif dep:
        note = (f"The recommendation ({real or 'none'}) depends on {X}'s debate: removed -> {cases['removed'].recommended or 'none'}, flipped -> "
                f"{cases['flipped'].recommended or 'none'}.")
    else:
        note = (f"The recommendation ({real or 'none'}) does not depend on {X}'s debate: it is the same with the debate removed and flipped, so "
                f"the rules on prices, not the AI debate, decided it.")
    return Counterfactual(recommended=real, removed=cases["removed"], flipped=cases["flipped"], depends_on_debate=dep, note=note)
