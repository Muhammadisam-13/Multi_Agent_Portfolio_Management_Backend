"""Q3, the portfolio advisor for an existing portfolio (advisor build plan B5a; rules: docs/advisor/advisor-portfolio.md; D52).

PURE code: no model call, no route, no debate run (B5b adds the route, the debates and the explanation). Every number comes from prices dated on
or before as_of, through `AdvisorData` (B1), its `ScoreBook` (B2) and its `AsOfView`. A change of risk level or goal recomputes no scorecard and
needs no debate. Built from the B3 / B4 pieces: the starter's screens, minimum variance and fit-tilted weights (`_Planner`), the Q2 rows, lots,
fees, destination caps and the band retry (`stock._Advisor`), the starter's simulation settings.

    build_portfolio(request, data, debate_views=None) -> PortfolioPlan     the T0 diagnosis, three candidate portfolios, the recommended one,
                                                                          the trades still to debate (largest first) and the advice counterfactual

Steps (each a rule id in the trace; the ids are in portfolio_schemas.PORTFOLIO_RULES):
1. T0 for every holding (code only): value at the last close on or before as_of, weight against the level's cap, its share of the portfolio's
   risk, correlated pairs (the level's pairwise cap is the main guard), the sector proxy (labelled proxy), goal fit, the stored debate view if the
   caller gives one, evidence depth. Flags; only flagged holdings need attention. The portfolio against the band of the requested risk and goal.
2. Three candidate portfolios under a turnover limit: minimal change (rule fixes only: a breach exit, trims to the weight cap and the pair cap, a
   uniform trim when above the band), balanced (also half of a confident 'down' sold, spare cash into new low-correlation candidates in
   minimum-variance proportions), goal-focused (a confident 'down' sold in full, small moves out of holdings that fail the goal's filter, spare
   cash into more candidates in fit-tilted proportions).
3. A stock is bought only on a passing debate; a stock that cannot be debated is never bought. Buys still waiting for their debate are "not yet
   fully checked": listed with their size, left out of the portfolio shown. `to_debate` ranks them by size for the job (at most K new debates).
4. Each candidate: trades with lots and fees, turnover, new weights, the band label (buys retried once when above), the 80 % range and the chance of
   a loss, debate ids, scorecard ids, evidence depth, the breaches it leaves. The recommendation does no harm, then the counterfactual.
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
from app.advisor.portfolio_schemas import (CANDIDATE_TITLE, PORTFOLIO_RULES, Candidate, Counterfactual, CounterfactualCase, Destination, Flag,
                                           HoldingDiagnosis, IntakeQuestion, PairInfo, PendingTrade, PortfolioDiagnosis, PortfolioInputError,
                                           PortfolioPlan, PortfolioRequest, PortfolioTrade, ProxyGroupInfo)
from app.advisor.riskband import band_for, band_label, limits_for_level
from app.advisor.scorecard import rank
from app.advisor.starter import SCREEN_RULES, SETTINGS_PREFIXES, _paisa, _Planner, _pkr, _r, debate_problem
from app.advisor.starter_schemas import AI_WARNING, HORIZON_TEXT, DebateView, Outcomes, StarterRequest, TraceEntry
from app.advisor.stock import RETRY_STEPS, _Advisor, flipped, row_of
from app.advisor.stock_schemas import BandRetry, OptionRisk
from app.advisor.weights import ann_vol, max_drawdown
from app.core.config import Settings
from app.portfolio.fees import NOT_MODELLED_TAX, side_pct
from app.portfolio.simulate import simulate
from app.portfolio.sizing import round_down_to_lot, trim_to_cap

CASH = "CASH"
PORT = "PORTFOLIO"
KINDS = ("minimal", "balanced", "goal_focused")
CHECK_ORDER = {"rule": 0, "small_move": 1, "debate_view": 2, "needs_debate": 3}
INTAKE_FIELDS = ("risk_level", "goal", "horizon", "holdings_or_cash")


# --- intake --------------------------------------------------------------------------------------------------------------------------------
def intake_questions(missing: list[str]) -> list[IntakeQuestion]:
    """The questions an advisor asks before a review (advisor-plan section 5, step 1). P3_INTAKE: nothing else runs, no model is called."""
    q = {"risk_level": IntakeQuestion(field="risk_level", text="Which risk level should this review use?",
                                      options=["Conservative", "Balanced", "Growth"],
                                      note="Your profile's level is the default; a different level applies to this review only."),
         "goal": IntakeQuestion(field="goal", text="What is the main goal of this money?",
                                options=["growth", "income", "stability", "preserve", "balanced"]),
         "horizon": IntakeQuestion(field="horizon", text="When might you need this money?", options=["under_1y", "1_3y", "3y_plus"]),
         "holdings_or_cash": IntakeQuestion(field="holdings", text="Which PSX stocks do you hold (ticker, lots, average cost per share), and how much "
                                                                   "cash or new cash can the review use?",
                                            note="At least one holding with lots, or some cash, is needed.")}
    return [q[m] for m in INTAKE_FIELDS if m in missing]


def missing_intake(body: Mapping) -> list[str]:
    """Which intake fields a raw request lacks (None or empty)."""
    out = [f for f in ("risk_level", "goal", "horizon") if not body.get(f)]
    holds = body.get("holdings") or []
    if not any((h.get("lots") or 0) > 0 for h in holds if isinstance(h, Mapping)) and not (body.get("cash_pkr") or 0) and not (body.get("new_cash_pkr") or 0):
        out.append("holdings_or_cash")
    return out


# --- the review ------------------------------------------------------------------------------------------------------------------------------
class _Review(_Advisor):
    """One review at one risk level and goal. Reuses B4's lots, fees, destination caps and splits (`_Advisor`) and the starter's screens and
    weights (`_Planner`). `shared` keeps the return series and correlations between the rebuilds of one call (the counterfactual)."""

    def __init__(self, req: PortfolioRequest, data: AdvisorData, views: Mapping[str, DebateView], s: Settings, memo: dict, shared: dict):
        self.req, self.data, self.views, self.s, self.memo, self.shared = req, data, views, s, memo, shared
        self.level, self.goal = req.risk_level, req.goal
        self.risk = limits_for_level(self.level, self.goal)
        self.book = data.scorebook(req.as_of)
        self.view = data.as_of_view(req.as_of)
        self.ranking = rank(self.book, self.level, self.goal, s)
        self.fit = {e.ticker: e.overall for e in self.ranking.entries}
        self.entry = {e.ticker: e for e in self.ranking.entries}
        self.L = s.history_lookback_days
        self.d = req.as_of.isoformat()
        self.src = data.market.name
        self.trace: list[TraceEntry] = []
        self.notes: list[str] = []
        self.X = None
        self.rs = s.model_copy(update={"advisor_stock_composite_min": s.advisor_portfolio_composite_min})   # the Q2 rows at the portfolio's threshold
        self.min_joint = s.advisor_starter_min_joint_days

    # --- holdings ------------------------------------------------------------------------------------------------------------------------
    def value_holdings(self) -> None:
        self.shares: dict[str, int] = {}
        self.price: dict[str, float] = {}
        self.pdate: dict[str, object] = {}
        self.lot: dict[str, int] = {}
        self.avg: dict[str, float] = {}
        zero = []
        for h in self.req.holdings:
            lc = self.last_close(h.ticker)
            if lc is None:
                raise PortfolioInputError(f"holding {h.ticker} has no price on or before {self.d} in {self.src}; it cannot be valued, so the "
                                          f"portfolio's weights would be wrong. Remove it or pick another date")
            self.lot[h.ticker] = self.data.lot_size(h.ticker).shares
            self.price[h.ticker], self.pdate[h.ticker] = lc
            self.avg[h.ticker] = h.avg_cost_pkr
            if h.lots > 0:
                self.shares[h.ticker] = h.lots * self.lot[h.ticker]
            else:
                zero.append(h.ticker)
        self.held = sorted(self.shares)
        self.cash_p = _paisa(self.req.cash_pkr) + _paisa(self.req.new_cash_pkr)
        self.equity_p = self.cash_p + sum(_paisa(n * self.price[t]) for t, n in self.shares.items())
        self.E = _pkr(self.equity_p)
        self.states = {t: self.view.state(t, self.L) for t in self.held}
        self.fresh = {t: self.states[t].fresh for t in self.held}
        stale = [t for t in self.held if self.pdate[t] != self.req.as_of]
        self.t("P3_HOLDINGS", f"{len(self.held)} holding(s) with lots valued at their last close on or before {self.d} ({self.src}); equity PKR "
                              f"{self.E:,.2f} = cash PKR {self.req.cash_pkr:,.2f} + new cash PKR {self.req.new_cash_pkr:,.2f} + holdings"
                              + (f"; stale (no price on {self.d}, never traded by this review): {', '.join(stale)}" if stale else "") + ".", self.held)
        if stale:
            self.notes.append(f"Valued at an older close (no price on {self.d}), so no trade in them can be priced: "
                              + ", ".join(f"{t} ({self.pdate[t]})" for t in stale) + ".")
        if zero:
            self.notes.append(f"Listed with no lots, so not reviewed: {', '.join(sorted(zero))}.")
        sreq = StarterRequest(amount_pkr=max(self.E, 0.01), risk_level=self.level, goal=self.goal, horizon=self.req.horizon,
                              experience="intermediate", as_of=self.req.as_of)
        self.pl = _Planner(sreq, self.level, self.data, {}, self.s, self.book, self.view)    # reused: the screens, minimum variance, tilted weights
        self.breach: dict[str, str] = {}
        for t in self.held:
            st = self.states[t]
            if st.fresh and (st.median_value_20 is None or st.median_value_20 < self.risk.min_liquidity_pkr):
                mv = st.median_value_20
                self.breach[t] = (f"{t}'s 20-day median traded value {'is unknown' if mv is None else f'PKR {mv:,.0f}'} to {self.d} is below the "
                                  f"{self.level} minimum of PKR {self.risk.min_liquidity_pkr:,.0f} (app/portfolio/risk.py)")

    def row(self, t: str) -> str:
        return row_of(self.views.get(t), self.rs)[0]

    # --- returns and correlations (numpy, shared between rebuilds) --------------------------------------------------------------------------
    def dates(self) -> list:
        """The last HISTORY_LOOKBACK_DAYS trading days to as_of (any stock traded): the window of every correlation and risk number."""
        if "dates" not in self.shared:
            days: set = set()
            for f in self.view.frames.values():
                if len(f):
                    days.update(f["date"].iloc[-(self.L + 1):])
            self.shared["dates"] = sorted(days)[-self.L:]
        return self.shared["dates"]

    def series(self, t: str) -> np.ndarray:
        """Daily close-to-close returns of t on `dates()` (NaN where it did not trade or on a suspected bonus / split day)."""
        ser = self.shared.setdefault("series", {})
        if t not in ser:
            f = self.view.frame(t)
            if f is None or len(f) < 2:
                ser[t] = np.full(len(self.dates()), np.nan)
            else:
                x = pd.Series(f["close"].to_numpy(dtype=float), index=list(f["date"])).pct_change()
                bad = {e.date for e in self.view.breaks(t)}
                if bad:
                    x[[d in bad for d in x.index]] = np.nan
                ser[t] = x.reindex(self.dates()).to_numpy(dtype=float)
        return ser[t]

    def pair_corr(self, a: str, b: str) -> float | None:
        """Daily-return correlation on the days both traded in the window; None (unknown) with fewer than ADVISOR_STARTER_MIN_JOINT_DAYS."""
        cache = self.shared.setdefault("corr", {})
        key = (min(a, b), max(a, b))
        if key not in cache:
            x, y = self.series(key[0]), self.series(key[1])
            m = np.isfinite(x) & np.isfinite(y)
            c = None
            if m.sum() >= self.min_joint:
                xs, ys = x[m], y[m]
                if xs.std() > 0 and ys.std() > 0:
                    c = float(np.corrcoef(xs, ys)[0, 1])
            cache[key] = c
        return cache[key]

    def joint(self, tickers: list[str]) -> pd.DataFrame:
        arr = np.column_stack([self.series(t) for t in tickers])
        ok = np.isfinite(arr).all(axis=1)
        return pd.DataFrame(arr[ok], index=[d for d, k in zip(self.dates(), ok) if k], columns=tickers)

    # --- evaluation (overrides B4's: the whole portfolio, constant-mix outcomes) -----------------------------------------------------------
    def risk_of(self, values: dict[str, float], equity: float) -> tuple[OptionRisk | None, str | None, pd.DataFrame]:
        tickers = sorted(t for t, v in values.items() if v > 0)
        if not tickers or equity <= 0:
            return None, "no stock is held after this: the portfolio is all cash", pd.DataFrame()
        r = self.joint(tickers)
        if len(r) < self.min_joint:
            return None, (f"only {len(r)} days in the last {self.L} trading days to {self.d} on which every holding traded (at least {self.min_joint} "
                          f"needed); the risk band cannot be judged, so this portfolio is not recommended"), r
        w = np.array([values[t] / equity for t in tickers])
        pr = r.to_numpy(dtype=float) @ w
        vol, dd = ann_vol(pr), max_drawdown(pr)
        band = band_label(vol, dd, self.level, self.goal, self.s)
        return OptionRisk(volatility_pct=_r(vol, 2), worst_drawdown_1y_pct=_r(dd, 2), days=len(r), first_date=r.index[0], last_date=r.index[-1],
                          source=f"computed from {self.src}", band=band.as_dict()), None, r

    def risk_shares(self, values: dict[str, float], equity: float) -> dict[str, float]:
        """Each holding's share of the portfolio's variance (Euler contribution w_i (S w)_i / w'S w); empty when not measurable."""
        tickers = sorted(t for t, v in values.items() if v > 0)
        if not tickers or equity <= 0:
            return {}
        r = self.joint(tickers)
        if len(r) < self.min_joint:
            return {}
        cov = np.atleast_2d(np.cov(r.to_numpy(dtype=float), rowvar=False, ddof=1))
        w = np.array([values[t] / equity for t in tickers])
        sw = cov @ w
        var = float(w @ sw)
        if var <= 0:
            return {}
        return {t: _r(float(w[i] * sw[i] / var), 4) for i, t in enumerate(tickers)}

    def outcomes(self, values: dict[str, float], r: pd.DataFrame, fees_p: int) -> Outcomes | None:
        """P3_OUTCOMES: the block bootstrap of the stock part held at today's weights each day (one column, so memory does not grow with the
        number of holdings), today's fees and the selling fees of every holding at the end, as a share of equity before the trades."""
        want = self.s.advisor_starter_horizon_days[self.req.horizon]
        tickers = sorted(t for t, v in values.items() if v > 0)
        V = sum(values[t] for t in tickers)
        if not tickers or V <= 0 or r.empty:
            return None
        h = min(want, len(r))
        p = r[tickers].to_numpy(dtype=float) @ np.array([values[t] / V for t in tickers])
        exit_pct = sum(values[t] * side_pct("sell", self.price[t], self.s) for t in tickers) / V
        try:
            sim = simulate(pd.DataFrame({PORT: p}, index=r.index), {PORT: V}, self.E, self.E, h, draws=self.s.advisor_starter_sim_draws,
                           block=self.s.sim_block_days, seed=self.s.sim_seed, fees_now_pkr=_pkr(fees_p), exit_fee_pct={PORT: exit_pct},
                           target_pct=0.0, max_loss_per_day_pct=0.0)
        except ValueError:
            return None
        if sim is None:
            return None
        note = (f"block bootstrap of the holdings' joint daily returns after these trades, the stock part held at today's weights each day (blocks of "
                f"{self.s.sim_block_days} days, seed {self.s.sim_seed}); a resampling of history, not a forecast; P&L of the whole portfolio (cash "
                f"earns nothing) as a share of equity before the trades, after today's fees and the selling fees of every holding at the end; "
                f"capital-gains tax not included")
        if self.req.horizon != "under_1y" or h < want:
            note += f"; the horizon is {HORIZON_TEXT[self.req.horizon]}, but {h} trading days are simulated (the history used is {self.L} days)"
        return Outcomes(horizon=self.req.horizon, days_requested=want, days_simulated=h, draws=sim.n_draws, block_days=sim.block_days, seed=sim.seed,
                        history_rows=sim.n_rows, first_date=r.index[0], last_date=r.index[-1], mean_pct=_r(sim.mean_pct, 2),
                        median_pct=_r(sim.median_pct, 2), p10_pct=_r(sim.p10_pct, 2), p90_pct=_r(sim.p90_pct, 2), share_loss=_r(sim.share_loss, 4),
                        source=f"computed from {self.src}", note=note)

    def evaluate(self, trades: list, with_outcomes: bool = False) -> dict:
        key = ("p", self.req.model_dump_json(), tuple((x.ticker, x.side, x.shares) for x in trades), with_outcomes)
        if key in self.memo:
            return self.memo[key]
        shares = dict(self.shares)
        cash_p, fees_p, turn_p = self.cash_p, 0, 0
        for x in trades:
            shares[x.ticker] = shares.get(x.ticker, 0) + (x.shares if x.side == "buy" else -x.shares)
            cash_p += _paisa(x.cash_effect_pkr)
            fees_p += _paisa(x.fees.total_pkr)
            turn_p += _paisa(x.value_pkr)
        shares = {t: n for t, n in shares.items() if n > 0}
        values = {t: _pkr(_paisa(n * self.price[t])) for t, n in shares.items()}
        e_after = _pkr(cash_p) + sum(values.values())
        before = {t: _r(_pkr(_paisa(n * self.price[t])) / self.E, 6) for t, n in sorted(self.shares.items())}
        before[CASH] = _r(_pkr(self.cash_p) / self.E, 6)
        after = {t: _r(v / e_after, 6) for t, v in sorted(values.items())} if e_after > 0 else {}
        after[CASH] = _r(_pkr(cash_p) / e_after, 6) if e_after > 0 else 1.0
        risk, note, r = self.risk_of(values, e_after)
        out = {"cash_after_p": cash_p, "fees_p": fees_p, "turn_p": turn_p, "before": before, "after": after, "risk": risk, "risk_note": note,
               "values": values, "shares": shares, "e_after": e_after, "fit_after": self.fit_of(values),
               "outcomes": self.outcomes(values, r, fees_p) if with_outcomes and risk is not None else None}
        self.memo[key] = out
        return out

    def above(self, ev: dict, share: float = 1.0) -> bool:
        """Above the band, or (share < 1) above `share` of its upper edges (the retry's aim)."""
        risk = ev["risk"]
        if risk is None:
            return False
        if share >= 1:
            return risk.band["label"] == "above"
        band = band_for(self.level, self.goal, self.s)
        return risk.volatility_pct > share * band.vol_high + 1e-9 or risk.worst_drawdown_1y_pct > share * band.drawdown_high + 1e-9

    # --- step 1: T0 diagnosis --------------------------------------------------------------------------------------------------------------
    def pairs(self, values: dict[str, float], equity: float) -> list[PairInfo]:
        mc, cap = self.risk.max_correlation, self.risk.pair_max_weight
        out = []
        names = sorted(t for t, v in values.items() if v > 0)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                c = self.pair_corr(a, b)
                if c is not None and c > mc:
                    w = (values[a] + values[b]) / equity if equity > 0 else 0.0
                    out.append(PairInfo(a=a, b=b, correlation=_r(c, 4), weight=_r(w, 6), cap=cap, over_cap=w > cap + 1e-9))
        return sorted(out, key=lambda p: (-p.weight, p.a, p.b))

    def diagnose(self) -> tuple[list[HoldingDiagnosis], PortfolioDiagnosis]:
        E, cap, mc = self.E, self.risk.max_weight, self.risk.max_correlation
        values = {t: _pkr(_paisa(n * self.price[t])) for t, n in self.shares.items()}
        risk, note, _ = self.risk_of(values, E)
        rshare = self.risk_shares(values, E) if risk is not None else {}
        pairs = self.pairs(values, E)
        self.pair_list = pairs
        proxy = self.book.proxy
        groups: dict[str, list[str]] = {}
        for t in self.held:
            g = proxy.groups.get(t)
            if g:
                groups.setdefault(g, []).append(t)
        ginfo = [ProxyGroupInfo(group=f"{g} ({proxy.note})", tickers=ts, weight=_r(sum(values[t] for t in ts) / E, 6), sector_cap=self.risk.sector_max_weight,
                                over_cap=sum(values[t] for t in ts) / E > self.risk.sector_max_weight + 1e-9)
                 for g, ts in sorted(groups.items()) if len(ts) > 1]
        flag_mult = self.s.advisor_portfolio_risk_share_mult
        rows: list[HoldingDiagnosis] = []
        for t in self.held:
            st, v = self.states[t], values[t]
            w = v / E if E > 0 else 0.0
            e = self.entry.get(t)
            m = self.book.metrics.get(t)
            vol = m.values.get("vol_250") if m is not None else None
            corr = {o: c for o in self.held if o != t and (c := self.pair_corr(t, o)) is not None}
            hi = sorted(o for o, c in corr.items() if c > mc)
            view = self.views.get(t)
            row, row_why = row_of(view, self.rs)
            flags: list[Flag] = []
            if w > cap + 1e-9:
                flags.append(Flag(code="over_cap", text=f"{w:.2%} of equity, above the {cap:.0%} cap at {self.level}", attention=True))
            if t in self.breach:
                flags.append(Flag(code="illiquid", text=self.breach[t], attention=True))
            for p in pairs:
                if p.over_cap and t in (p.a, p.b):
                    o = p.b if t == p.a else p.a
                    flags.append(Flag(code="correlated_pair_over_cap", text=f"with {o} (correlation {p.correlation:.2f} over the last {self.L} trading days "
                                                                             f"to {self.d}, above {mc:g}): together {p.weight:.2%} of equity, above the "
                                                                             f"pair cap of {p.cap:.1%}", attention=True))
            rs = rshare.get(t)
            if rs is not None and rs > flag_mult * cap + 1e-9:
                flags.append(Flag(code="high_risk_share", text=f"carries {rs:.1%} of the portfolio's risk, above {flag_mult:g} x the {cap:.0%} weight cap "
                                                               f"(ADVISOR_PORTFOLIO_RISK_SHARE_MULT)", attention=True))
            if e is None:
                flags.append(Flag(code="not_scored", text=f"not in the scoring universe on {self.d} ({self.book.excluded.get(t, 'no prices')}): no fit "
                                                          f"score and no goal check", attention=True))
            elif not e.passed:
                flags.append(Flag(code="fails_goal_filter", text=f"fails the {self.goal} goal's filter: {e.reason}", attention=True))
            if not st.fresh:
                flags.append(Flag(code="stale_price", text=f"no price on {self.d} (last {self.pdate[t]}): it cannot be traded in this review", attention=True))
            if row == "down_confident":
                flags.append(Flag(code="debate_down", text=f"its stored debate says down: {row_why}", attention=True))
            if not self.data.can_debate(t):
                flags.append(Flag(code="not_debatable", text="not debatable (not in app/data/universe.json): it is never bought or added to",
                                  attention=False))
            for gi in ginfo:
                if gi.over_cap and t in gi.tickers:
                    flags.append(Flag(code="proxy_group_over_sector_cap", text=f"its correlation group {gi.group} is {gi.weight:.2%} of equity, above "
                                                                               f"the {gi.sector_cap:.0%} sector cap; a proxy, shown for information, "
                                                                               f"no trade is made on it", attention=False))
            info = self.data.universe.get(t)
            h = next(x for x in self.req.holdings if x.ticker == t)
            rows.append(HoldingDiagnosis(
                ticker=t, name=info.company_name if info else t, lots=h.lots, shares=self.shares[t], price_pkr=self.price[t], price_date=self.pdate[t],
                price_source=self.src, stale=self.pdate[t] != self.req.as_of, value_pkr=v, weight=_r(w, 6), cap=cap, over_cap=w > cap + 1e-9,
                avg_cost_pkr=h.avg_cost_pkr, unrealised_pkr=_r((self.price[t] - h.avg_cost_pkr) * self.shares[t], 2),
                unrealised_pct=_r(100 * (self.price[t] / h.avg_cost_pkr - 1), 2), scorecard_id=self.book.item_id(t) if m is not None else None,
                fit_score=_r(self.fit[t], 2) if self.fit.get(t) is not None else None, goal_filter_passed=e.passed if e is not None else None,
                goal_filter_reason=e.reason if e is not None else None, volatility_250_pct=_r(vol, 2) if vol is not None else None, risk_share=rs,
                correlated_with=hi, max_corr_with_holdings=_r(max(corr.values()), 4) if corr else None, sector_proxy=proxy.label_of(t),
                median_value_20_pkr=st.median_value_20, can_debate=self.data.can_debate(t), evidence_depth=self.data.evidence_depth(t, self.req.as_of).depth,
                debate=view, debate_row=row, flags=flags, needs_attention=any(f.attention for f in flags)))
        attention = [x.ticker for x in rows if x.needs_attention]
        breaches = [f"{x.ticker} is {x.weight:.2%} of equity, above the {cap:.0%} cap" for x in rows if x.over_cap]
        breaches += [self.breach[t] for t in self.held if t in self.breach]
        breaches += [f"{p.a} and {p.b} correlate {p.correlation:.2f} and together are {p.weight:.2%} of equity, above the pair cap of {p.cap:.1%}"
                     for p in pairs if p.over_cap]
        label = risk.band["label"] if risk is not None else None
        if label == "above":
            breaches.append(f"the portfolio is above the {self.level} {self.goal} band: {risk.band['reason']}")
        cash_w = _pkr(self.cash_p) / E if E > 0 else 1.0
        if cash_w + 1e-9 < self.risk.cash_reserve:
            self.notes.append(f"Cash is {cash_w:.2%} of equity, under the {self.level} reserve of {self.risk.cash_reserve:.0%}; buys keep the reserve, "
                              f"and no stock is sold only to raise it.")
        if len(self.held) > self.risk.max_stocks:
            self.notes.append(f"{len(self.held)} holdings, more than the {self.level} level's {self.risk.max_stocks}; no new stock is added, and no "
                              f"holding is sold only for that (a full sale needs a confident, faithful 'down' or a rule breach).")
        stock_w = [values[t] / sum(values.values()) for t in self.held] if values and sum(values.values()) > 0 else []
        diag = PortfolioDiagnosis(equity_pkr=E, cash_pkr=_pkr(self.cash_p), cash_weight=_r(cash_w, 6), cash_reserve=self.risk.cash_reserve,
                                  holdings_count=len(self.held), max_stocks=self.risk.max_stocks, risk=risk, risk_note=note, band_label=label,
                                  pairs=pairs, proxy_groups=ginfo, proxy_note=proxy.note, hhi=_r(sum(x * x for x in stock_w), 4) if stock_w else None,
                                  fit_before=self.fit_of(values), attention=attention, ok_count=len(rows) - len(attention), breaches=breaches,
                                  source=f"computed from {self.src}")
        self.t("P3_T0", f"{len(rows)} holding(s) checked by code on {self.d}; {len(attention)} need attention"
                        + (f" ({', '.join(attention)})" if attention else "") + f"; {diag.ok_count} need none.", attention)
        self.t("P3_BAND", f"the portfolio now: " + (f"volatility {risk.volatility_pct:.2f} %, worst drawdown {risk.worst_drawdown_1y_pct:.2f} %, "
                                                    f"{risk.band['text'].lower()} ({self.level}, {self.goal})" if risk is not None else note) + ".")
        return rows, diag

    # --- step 2: destinations ------------------------------------------------------------------------------------------------------------
    def new_pool(self) -> list[tuple[object, float | None]]:
        """New candidates: scoring universe -> screens -> goal filter -> not held -> debatable -> correlation with every holding -> top N."""
        if "pool" in self.shared:
            for e, _ in self.shared["pool"]:                      # a rebuild (counterfactual) of the same request: the same pool, its prices again
                px, pd_ = self.last_close(e.ticker)
                self.price.setdefault(e.ticker, px)
                self.pdate.setdefault(e.ticker, pd_)
                self.lot.setdefault(e.ticker, self.data.lot_size(e.ticker).shares)
            return self.shared["pool"]
        s, mc = self.s, self.risk.max_correlation
        excl: Counter = Counter()
        pool = []
        for e in self.ranking.entries:
            t = e.ticker
            if t in self.shares:
                excl["held"] += 1
                continue
            hits = self.pl.screens(t, self.view.state(t, self.L))
            if hits:
                excl[hits[0][0]] += 1
                continue
            if not e.passed or e.overall is None:
                excl["R1_GOAL_FILTER"] += 1
                continue
            if not self.data.can_debate(t):
                excl["not debatable"] += 1
                continue
            worst, bad = None, False
            for h in self.held:
                c = self.pair_corr(t, h)
                if c is None or c > mc:
                    bad = True
                    break
                worst = c if worst is None else max(worst, c)
            if bad:
                excl["correlation"] += 1
                continue
            pool.append((e, worst))
            px, pd_ = self.last_close(t)
            self.price.setdefault(t, px)
            self.pdate.setdefault(t, pd_)
            self.lot.setdefault(t, self.data.lot_size(t).shares)
            if len(pool) >= s.advisor_portfolio_candidates:
                break
        for rule in SCREEN_RULES:
            if excl.get(rule):
                self.t(rule, f"{PORTFOLIO_RULES[rule]}: {excl[rule]} candidate(s) removed on {self.d}.")
        self.t("P3_DESTINATIONS", f"new candidates on {self.d} (debatable, screened, the {self.goal} filter, correlation at most {mc:g} with every "
                                  f"holding over the last {self.L} trading days): {', '.join(e.ticker for e, _ in pool) or 'none'}; left out: "
                                  + (", ".join(f"{k} {n}" for k, n in sorted(excl.items())) or "none") + ".", [e.ticker for e, _ in pool])
        self.shared["pool"] = pool
        return pool

    def add_pool(self, keep: dict[str, int], touched: set[str]) -> list[str]:
        """Holdings that may be added to: debatable, pass the goal's filter, traded on as_of, no rule breach, not sold in this candidate."""
        out = [t for t in self.held if keep.get(t, 0) > 0 and t not in touched and self.data.can_debate(t) and self.fresh[t] and t not in self.breach
               and (e := self.entry.get(t)) is not None and e.passed and e.overall is not None]
        return sorted(out, key=lambda t: (-self.fit[t], t))

    def destinations(self, kind: str, keep: dict[str, int], touched: set[str], values: dict[str, float]) -> list[Destination]:
        s = self.s
        N = s.advisor_portfolio_new_stocks[kind]
        n_after = sum(1 for t in self.held if keep.get(t, 0) > 0)
        room_new = max(0, self.risk.max_stocks - n_after)
        thr = s.advisor_portfolio_composite_min
        out: list[Destination] = []
        taken = 0

        def look(t: str, k: str, rank_: int, worst: float | None) -> None:
            nonlocal taken
            info = self.data.universe.get(t)
            base = dict(ticker=t, name=info.company_name if info else t, kind=k, rank=rank_, fit_score=_r(self.fit[t], 2), scorecard_id=self.book.item_id(t),
                        max_corr_with_holdings=_r(worst, 4) if worst is not None else None, evidence_depth=self.data.evidence_depth(t, self.req.as_of).depth)
            v = self.views.get(t)
            if v is None:
                out.append(Destination(**base, status="not_yet_checked", reason="not debated yet: a stock is bought only on a passing debate"))
                taken += 1
                return
            prob = debate_problem(v, thr)
            if prob:
                out.append(Destination(**base, status="rejected", reason=prob, debate=v))
                return
            out.append(Destination(**base, status="checked", debate=v, reason=f"its debate passed: {v.direction}, composite {v.composite:.2f} (at least "
                                                                             f"{thr:g}), not contested, not abstained"))
            taken += 1

        for i, (e, worst) in enumerate(self.new_pool(), start=1):
            if taken >= min(N, room_new):
                break
            look(e.ticker, "new", i, worst)
        cap_v = self.risk.max_weight * self.E
        for j, t in enumerate(self.add_pool(keep, touched), start=1):
            if taken >= N:
                break
            if values.get(t, 0.0) >= cap_v - self.price[t] * self.lot[t]:
                continue                                       # at the cap already: not one more lot fits
            corr = [c for o in self.held if o != t and keep.get(o, 0) > 0 and (c := self.pair_corr(t, o)) is not None]
            look(t, "add", j, max(corr) if corr else None)
        return out

    def dest_cap_value_p(self, d: Destination, values: dict[str, float]) -> int:
        cap = self.risk.max_weight * self.E - (values.get(d.ticker, 0.0) if d.kind == "add" else 0.0)
        mv = self.view.state(d.ticker, self.L).median_value_20
        if mv is not None:
            cap = min(cap, self.s.liquidity_max_share * mv)
        return max(0, int(math.floor(_paisa(cap))))

    # --- step 3: one candidate portfolio ---------------------------------------------------------------------------------------------------
    def ptrade(self, t: str, side: str, shares: int, rule: str, check: str, reason: str) -> PortfolioTrade:
        return PortfolioTrade(**self.trade(t, side, shares).model_dump(), rule=rule, check=check, reason=reason)

    def sells_of(self, plan: dict[str, dict]) -> list[PortfolioTrade]:
        out = []
        for t in sorted(plan):
            p = plan[t]
            if p["shares"] > 0:
                i = max(range(len(p["checks"])), key=lambda j: (CHECK_ORDER[p["checks"][j]], j))   # the strongest part names the trade
                out.append(self.ptrade(t, "sell", p["shares"], p["rules"][i], p["checks"][i], "; ".join(p["reasons"])))
        return out

    def candidate(self, kind: str) -> tuple[Candidate, dict[str, float]]:
        """One candidate portfolio; also returns {ticker: PKR} of its buys still waiting for a debate (for the ranking of trades)."""
        s, E = self.s, self.E
        limit = s.advisor_portfolio_turnover_max
        limit_p = int(math.floor(limit * self.equity_p))
        lot_of = self.lot
        plan: dict[str, dict] = {}
        rules: list[str] = []
        why: list[str] = []

        def keep_of() -> dict[str, int]:
            return {t: self.shares[t] - plan.get(t, {}).get("shares", 0) for t in self.held}

        def used_p() -> int:
            return sum(_paisa(n * self.price[t]) for t, n in ((t, p["shares"]) for t, p in plan.items()))

        def sell(t: str, n: int, rule: str, check: str, reason: str) -> int:
            room = limit_p - used_p()
            n = min(n, keep_of()[t], round_down_to_lot(_pkr(room) / self.price[t], lot_of[t]) if room > 0 else 0)
            if n <= 0:
                return 0
            p = plan.setdefault(t, {"shares": 0, "rules": [], "checks": [], "reasons": []})
            p["shares"] += n
            p["rules"].append(rule)
            p["checks"].append(check)
            p["reasons"].append(reason)
            if rule not in rules:
                rules.append(rule)
            return n

        # 1. rule fixes, the same in every candidate (P3_BREACH_EXIT, P3_TRIM_CAP, P3_PAIR_CAP), scaled together if they alone exceed the limit
        fixes: dict[str, list] = {}
        for t in self.held:
            if self.fresh[t] and t in self.breach:
                fixes[t] = [self.shares[t], "P3_BREACH_EXIT", f"sell all: {self.breach[t]}"]
        for t in self.held:
            if self.fresh[t] and t not in fixes:
                n = trim_to_cap(quantity=self.shares[t], price=self.price[t], equity=E, risk=self.risk, lot=lot_of[t])
                if n > 0:
                    fixes[t] = [n, "P3_TRIM_CAP", f"trim to the {self.risk.max_weight:.0%} cap ({self.shares[t] * self.price[t] / E:.2%} of equity now)"]
        left = {t: self.shares[t] - (fixes[t][0] if t in fixes else 0) for t in self.held}
        for p in self.pair_list:
            a, b = p.a, p.b
            if not (self.fresh[a] and self.fresh[b]):
                continue
            wa, wb = left[a] * self.price[a] / E, left[b] * self.price[b] / E
            if wa + wb <= self.risk.pair_max_weight + 1e-9 or wa <= 0 or wb <= 0:
                continue
            f = self.risk.pair_max_weight / (wa + wb)
            for t, o in ((a, b), (b, a)):
                keep = round_down_to_lot(left[t] * f, lot_of[t])
                n = left[t] - keep
                if n > 0:
                    text = (f"trim the correlated pair {a} / {b} (correlation {p.correlation:.2f}) from {wa + wb:.2%} to the {self.risk.pair_max_weight:.1%} "
                            f"pair cap, in proportion to their weights")
                    if t in fixes:
                        fixes[t][0] += n
                        fixes[t][2] += f"; {text}"
                        fixes[t].append("P3_PAIR_CAP")
                    else:
                        fixes[t] = [n, "P3_PAIR_CAP", text]
                    left[t] = keep
        # the caps must hold on the equity AFTER the trades (fees lower it): one more lot at a time until they do
        for _ in range(50):
            ev0 = self.evaluate([self.trade(t, "sell", x[0]) for t, x in sorted(fixes.items()) if x[0] > 0])
            va, ea = ev0["values"], ev0["e_after"]
            more = [t for t in sorted(fixes) if va.get(t, 0) > self.risk.max_weight * ea + 1e-6 and fixes[t][1] == "P3_TRIM_CAP"]
            for p in self.pairs(va, ea):
                if p.over_cap and p.a in fixes and p.b in fixes:
                    more.append(max((p.a, p.b), key=lambda t: (va.get(t, 0), t)))
            more = [t for t in dict.fromkeys(more) if fixes[t][0] + lot_of[t] <= self.shares[t]]
            if not more:
                break
            for t in more:
                fixes[t][0] += lot_of[t]
        total_p = sum(_paisa(x[0] * self.price[t]) for t, x in fixes.items())
        scale = 1.0
        if total_p > limit_p:
            scale = limit_p / total_p
            why.append(f"The rule fixes alone would trade {_pkr(total_p) / E:.2%} of equity, above the {limit:.0%} turnover limit, so each is cut to "
                       f"{scale:.0%} of its size: the breaches are reduced, not fully fixed, this time.")
        for t in sorted(fixes):
            n, rule, text = fixes[t][0], fixes[t][1], fixes[t][2]
            n = round_down_to_lot(n * scale, lot_of[t]) if scale < 1 else n
            sell(t, n, rule, "rule", text)
            for extra in fixes[t][3:]:
                if extra not in rules:
                    rules.append(extra)
        # P3_BAND_SCALE: still above the band -> every traded stock holding trimmed by the same share (largest share kept that reaches the aim)
        ev = self.evaluate(self.sells_of(plan))
        if self.above(ev):
            share = s.advisor_starter_vol_retry_share
            base = keep_of()
            done = False
            for k in RETRY_STEPS:
                trial = {t: dict(p, rules=list(p["rules"]), checks=list(p["checks"]), reasons=list(p["reasons"])) for t, p in plan.items()}
                extra = {t: base[t] - round_down_to_lot(base[t] * k, lot_of[t]) for t in self.held if self.fresh[t] and base[t] > 0}
                add_p = sum(_paisa(n * self.price[t]) for t, n in extra.items())
                if used_p() + add_p > limit_p:
                    break
                for t, n in extra.items():
                    if n > 0:
                        p = trial.setdefault(t, {"shares": 0, "rules": [], "checks": [], "reasons": []})
                        p["shares"] += n
                        p["rules"].append("P3_BAND_SCALE")
                        p["checks"].append("rule")
                        p["reasons"].append(f"trim every holding to {k:.0%} of its lots to bring the portfolio inside the {self.level} {self.goal} band")
                if not self.above(self.evaluate(self.sells_of(trial)), share):
                    plan.clear()
                    plan.update(trial)
                    rules.append("P3_BAND_SCALE")
                    why.append(f"The holdings were above the band, so every holding is trimmed to {k:.0%} of its lots (aiming at {share:.0%} of the band's "
                               f"upper edges); the money stays in cash.")
                    done = True
                    break
            if not done:
                why.append(f"The holdings are above the band, and trimming them all evenly cannot bring the portfolio inside it within the {limit:.0%} "
                           f"turnover limit, so no such trim is made.")
        # 2. debate sales (P3_DEBATE_SELL): only on a confident, faithful down
        if kind != "minimal":
            for t in self.held:
                k = keep_of()[t]
                if k <= 0 or not self.fresh[t] or self.row(t) != "down_confident":
                    continue
                n = k if kind == "goal_focused" else (k // lot_of[t] // 2) * lot_of[t]
                what = "sell all" if kind == "goal_focused" else "sell half"
                if sell(t, n, "P3_DEBATE_SELL", "debate_view", f"{what}: {row_of(self.views.get(t), self.rs)[1]}"):
                    why.append(f"{t}'s debate says down, confidently and faithfully: {what} of what is left.")
        # 3. goal moves (P3_GOAL_MOVE): goal-focused, small moves out of holdings that fail the goal's filter
        if kind == "goal_focused":
            share = s.advisor_stock_move_share
            for t in self.held:
                e = self.entry.get(t)
                k = keep_of()[t]
                if e is None or e.passed or k <= 0 or not self.fresh[t] or self.row(t) != "weak":
                    continue
                n = round_down_to_lot(k * share, lot_of[t])
                if sell(t, n, "P3_GOAL_MOVE", "small_move", f"sell {share:.0%} of the lots: it fails the {self.goal} goal's filter ({e.reason})"):
                    why.append(f"{t} fails the {self.goal} goal's filter: {share:.0%} of its lots move to stocks that pass it.")
        sells = self.sells_of(plan)
        ev = self.evaluate(sells)
        keep = keep_of()
        touched = {t for t, p in plan.items() if p["shares"] > 0}
        # 4. buys (P3_DESTINATIONS, P3_BUY_DEBATE, P3_PROPORTIONS, P3_BUDGET)
        dests: list[Destination] = []
        buys: list[PortfolioTrade] = []
        pending: list[PendingTrade] = []
        waiting: dict[str, float] = {}
        retry: BandRetry | None = None
        if kind != "minimal":
            dests = self.destinations(kind, keep, touched, ev["values"])
            active = [d for d in dests if d.status in ("checked", "not_yet_checked")]
            if active:
                names = [d.ticker for d in active]
                if kind == "balanced":
                    props, method = self.split(names)
                else:
                    w = self.pl._tilted(names, 1.0, self.fit)
                    props, method = {t: float(x) for t, x in zip(names, w)}, "fit-score-tilted weights (in proportion to each fit score; not a forecast)"
                reserve_p = int(math.ceil(self.risk.cash_reserve * self.equity_p))
                avail_p = max(0, ev["cash_after_p"] - reserve_p)
                room_p = max(0, limit_p - ev["turn_p"])
                budget_p = min(avail_p, room_p)
                binding = "cash above the reserve" if avail_p <= room_p else f"the {limit:.0%} turnover limit"
                sizes = {d.ticker: self.buy_shares(d.ticker, min(int(math.floor(budget_p * props[d.ticker])), self.dest_cap_value_p(d, ev["values"])))
                         for d in active}
                for d in active:
                    n = sizes[d.ticker]
                    if n <= 0:
                        d.reason += f"; one lot does not fit its share of the PKR {_pkr(budget_p):,.2f} to invest"
                    elif d.status == "not_yet_checked":
                        v = _paisa(n * self.price[d.ticker])
                        waiting[d.ticker] = _pkr(v)
                        pending.append(PendingTrade(ticker=d.ticker, side="buy", lots=n // self.lot[d.ticker], shares=n, value_pkr=_pkr(v),
                                                    share_of_equity=_r(_pkr(v) / E, 6), reason="not yet fully checked: its debate has not run; "
                                                                                              "not in this portfolio until it passes"))

                def build(k: float) -> list[PortfolioTrade]:
                    out = []
                    for d in active:
                        if d.status != "checked" or sizes[d.ticker] <= 0:
                            continue
                        n = sizes[d.ticker] if k >= 1 else self.buy_shares(d.ticker, int(math.floor(_paisa(sizes[d.ticker] * self.price[d.ticker]) * k)))
                        if n > 0:
                            out.append(self.ptrade(d.ticker, "buy", n, "P3_BUY_DEBATE", "debate_view",
                                                   f"{'add to' if d.kind == 'add' else 'buy'} {d.ticker} ({method}; budget limited by {binding}); "
                                                   f"{d.reason}"))
                    return out

                buys = build(1.0)
                if buys:
                    rules += ["P3_DESTINATIONS", "P3_BUY_DEBATE", "P3_PROPORTIONS", "P3_BUDGET"]
                    why.append("Buy " + ", ".join(f"{b.shares} share(s) of {b.ticker}" for b in buys) + f" ({method}).")
                    if self.above(self.evaluate(sells + buys)):
                        share = s.advisor_starter_vol_retry_share
                        band = band_for(self.level, self.goal, s)
                        retry = BandRetry(used=False, scale=1.0, before_label="above", after_label="above",
                                          reason="no smaller size of the buys brings the portfolio inside the band while buying at least one lot of each; "
                                                 "not recommended")
                        for k in RETRY_STEPS:
                            alt = build(k)
                            if {x.ticker for x in alt} != {x.ticker for x in buys}:
                                break
                            if not self.above(self.evaluate(sells + alt), share):
                                buys = alt
                                retry = BandRetry(used=True, scale=k, before_label="above", after_label=self.evaluate(sells + alt)["risk"].band["label"],
                                                  reason=f"retried once: the buys scaled to {k:.0%} to aim at {share:.0%} of the band's upper edges "
                                                         f"({share * band.vol_high:.2f} % volatility, {share * band.drawdown_high:.2f} % worst drawdown); "
                                                         f"the rest stays in cash")
                                break
                        rules.append("P3_BAND_RETRY")
                if pending:
                    rules.append("P3_NOT_CHECKED")
                    why.append("Not yet fully checked (left out until its debate passes): " + ", ".join(f"{p.ticker} PKR {p.value_pkr:,.2f}" for p in pending) + ".")
        trades = sells + buys
        ev = self.evaluate(trades, with_outcomes=True)
        after_v, e_after = ev["values"], ev["e_after"]
        left_breaches = [f"{t} stays above the {self.risk.max_weight:.0%} cap ({v / e_after:.2%})" for t, v in sorted(after_v.items())
                         if v > self.risk.max_weight * e_after + 0.5 and t in self.shares]
        left_breaches += [f"{t} is still held: {self.breach[t]}" for t in self.held if t in self.breach and ev["shares"].get(t, 0) > 0]
        left_breaches += [f"{p.a} and {p.b} together stay above the pair cap ({p.weight:.2%})" for p in self.pairs(after_v, e_after) if p.over_cap]
        if ev["risk"] is not None and ev["risk"].band["label"] == "above":
            left_breaches.append(f"the portfolio stays above the band: {ev['risk'].band['reason']}")
        involved = sorted({x.ticker for x in trades} | {p.ticker for p in pending})
        c = Candidate(id=f"cand-{kind}", kind=kind, title=CANDIDATE_TITLE[kind], trades=trades, pending_trades=pending, fees_pkr=_pkr(ev["fees_p"]),
                      turnover_pkr=_pkr(ev["turn_p"]), turnover_pct=_r(100 * ev["turn_p"] / self.equity_p, 2) if self.equity_p > 0 else 0.0,
                      turnover_limit_pct=_r(100 * limit, 2), cash_after_pkr=_pkr(ev["cash_after_p"]), weights_before=ev["before"],
                      weights_after=ev["after"], risk=ev["risk"], risk_note=ev["risk_note"],
                      band_label=ev["risk"].band["label"] if ev["risk"] is not None else None, band_retry=retry, outcomes=ev["outcomes"],
                      chance_of_loss=ev["outcomes"].share_loss if ev["outcomes"] is not None else None, fit_after=ev["fit_after"],
                      breaches_left=left_breaches, destinations=dests,
                      debate_ids=sorted({v.run_id for t in involved if (v := self.views.get(t)) is not None and v.run_id}),
                      scorecard_ids=[self.book.item_id(t) for t in involved if t in self.book.metrics],
                      evidence_depth={t: self.data.evidence_depth(t, self.req.as_of).depth for t in involved},
                      rules=list(dict.fromkeys(rules + ["P3_TURNOVER", "P3_BAND", "P3_OUTCOMES"])),
                      why=" ".join(why) if why else "No trade: nothing in this portfolio breaks a rule of your risk level that this candidate fixes.")
        return c, waiting

    # --- step 4: the recommendation ------------------------------------------------------------------------------------------------------
    def recommend(self, cands: list[Candidate]) -> tuple[str | None, str]:
        for c in cands:
            if c.band_label == "above":
                c.not_recommended_reason = "above your risk band" + (f" ({c.risk.band['reason']})" if c.risk else "")
            elif c.risk is None and any(v > 0 for k, v in c.weights_after.items() if k != CASH):
                c.not_recommended_reason = c.risk_note or "its risk could not be measured"
        ok = [c for c in cands if c.not_recommended_reason is None]
        if not ok:
            why = "No candidate portfolio can be recommended: every one is above your risk band or its risk cannot be measured."
            measured = [c for c in cands if c.risk is not None]
            if measured:
                low = min(measured, key=lambda c: (c.risk.volatility_pct, c.risk.worst_drawdown_1y_pct, c.turnover_pkr))
                why += (f" The lowest risk is '{low.title}' (volatility {low.risk.volatility_pct:.2f} %, worst drawdown "
                        f"{low.risk.worst_drawdown_1y_pct:.2f} %), shown for comparison, not as advice.")
            self.t("P3_RECOMMEND", why)
            return None, why
        order = {c.id: i for i, c in enumerate(cands)}
        best = min(ok, key=lambda c: (len(c.breaches_left), -(c.fit_after if c.fit_after is not None else -1.0), c.turnover_pkr, order[c.id]))
        best.recommended = True
        why = (f"{best.title}: of the candidates not above your risk band, it "
               + ("is the only one" if len(ok) == 1 else
                  "leaves the fewest rule breaches, then has the highest goal fit" + (f" ({best.fit_after:.2f})" if best.fit_after is not None else "")
                  + " and, on a tie, the smallest turnover")
               + ". Every candidate is shown; this is a ranking by rules, not a forecast.")
        greyed = [c.kind for c in cands if c.not_recommended_reason]
        if greyed:
            why += f" Not recommended: {', '.join(greyed)}."
        if any(c.pending_trades for c in cands):
            why += " Trades not yet fully checked are left out of every candidate until their debate passes."
        self.t("P3_RECOMMEND", why)
        return best.id, why


def _check(req: PortfolioRequest, data: AdvisorData, views: Mapping[str, DebateView]) -> None:
    latest = data.market.latest_date()
    if latest is None:
        raise PortfolioInputError(f"{data.market.name} has no prices")
    if req.as_of > latest:
        raise PortfolioInputError(f"as_of {req.as_of} is after the newest price in {data.market.name} ({latest}); nothing is fetched to fill the gap")
    if not data.market.has_day(req.as_of):
        raise PortfolioInputError(f"{req.as_of} is not a trading day in {data.market.name} (no stock has a price on it); pick a trading day")
    for t, v in views.items():
        if v.as_of is not None and v.as_of > req.as_of:
            raise PortfolioInputError(f"the debate view for {t} is dated {v.as_of}, after as_of {req.as_of} (look-ahead)")


def portfolio_plan_id(req: PortfolioRequest, views: Mapping[str, DebateView], price_source: str, s: Settings) -> str:
    cfg = {k: v for k, v in s.model_dump(mode="json").items() if k.startswith(SETTINGS_PREFIXES) or k in ("buy_confidence_min", "sell_confidence_min")}
    body = {"request": req.model_dump(mode="json"), "price_source": price_source, "settings": cfg,
            "views": {t: views[t].model_dump(mode="json") for t in sorted(views)}}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()


def _build(req: PortfolioRequest, data: AdvisorData, views: dict[str, DebateView], s: Settings, memo: dict, shared: dict,
           timings: dict | None) -> tuple[_Review, dict]:
    t0 = time.perf_counter()
    a = _Review(req, data, views, s, memo, shared)
    a.value_holdings()
    rows, diag = a.diagnose()
    t1 = time.perf_counter()
    cands, waiting = [], {}
    for kind in KINDS:
        c, w = a.candidate(kind)
        cands.append(c)
        for t, v in w.items():
            waiting[t] = max(waiting.get(t, 0.0), v)
    t2 = time.perf_counter()
    rec, why = a.recommend(cands)
    to_debate = sorted(waiting, key=lambda t: (-waiting[t], t))
    a.t("P3_RANK_TRADES", f"trades that need a debate, largest first: " + (", ".join(f"{t} (PKR {waiting[t]:,.2f})" for t in to_debate) or "none")
                          + f"; at most {s.advisor_portfolio_k_deep if req.review == 'deep' else s.advisor_portfolio_k_interactive} new debates "
                          f"for a {req.review} review (stored runs do not count).", to_debate)
    if timings is not None:
        timings.update(t0_s=round(t1 - t0, 3), candidates_s=round(t2 - t1, 3), holdings=len(rows))
    return a, dict(rows=rows, diag=diag, cands=cands, rec=rec, why=why, to_debate=to_debate, sizes={t: waiting[t] for t in to_debate})


def build_portfolio(req: PortfolioRequest, data: AdvisorData, debate_views: Mapping[str, DebateView] | None = None,
                    settings: Settings | None = None, *, counterfactual: bool = True, timings: dict | None = None) -> PortfolioPlan:
    """The review of an existing portfolio. Deterministic: the same inputs give the same plan. Call it again with debate_views once the stocks in
    `to_debate` are debated (and with the holdings' stored views). `timings` (optional) receives the seconds of each stage."""
    s = settings or data.settings
    views = {t.strip().upper(): v for t, v in (debate_views or {}).items()}
    _check(req, data, views)
    memo: dict = {}
    shared: dict = {}
    a, b = _build(req, data, views, s, memo, shared, timings)
    cf = None
    if counterfactual:
        t0 = time.perf_counter()
        cf = _counterfactual(req, data, views, s, memo, shared, a, b)
        a.t("P3_COUNTERFACTUAL", cf.note, cf.debated_holdings)
        if timings is not None:
            timings["counterfactual_s"] = round(time.perf_counter() - t0, 3)
    lot = data.lot_size(a.held[0] if a.held else "X")
    K = s.advisor_portfolio_k_deep if req.review == "deep" else s.advisor_portfolio_k_interactive
    assumptions = [f"Lot size {lot.shares} share(s) for every stock: {lot.status} ({lot.note}).",
                   "Fees: broker commission, sales tax on it, exchange / clearing charges and CVT from the FEE_* settings, rates TO CONFIRM with your "
                   "broker (app/portfolio/fees.py, D38).",
                   NOT_MODELLED_TAX,
                   f"Turnover = the value of every buy and every sale together, at most {s.advisor_portfolio_turnover_max:.0%} of equity before the trades "
                   f"(ADVISOR_PORTFOLIO_TURNOVER_MAX; the stricter of the two usual readings, D52).",
                   f"Prices are the last closes on or before {a.d} from {a.src}; candidates are the tickers in that data (survivorship).",
                   f"A debate looks {s.advisor_portfolio_debate_horizon_days} trading days ahead from {a.d} at level {s.advisor_portfolio_debate_level}; "
                   f"your horizon is {HORIZON_TEXT[req.horizon]}, so a debate is a check of the evidence now, not a forecast for the whole horizon.",
                   f"A {req.review} review runs at most {K} new debates; trades beyond it are not yet fully checked and can be checked on request.",
                   f"The sector proxy is a correlation group, not a sector: {a.book.proxy.note}. No trade is made on it."]
    warnings = [AI_WARNING, "Some picks will lose money, and the portfolio as a whole can lose too.",
                "Ranges are a resampling of one year of history with fees included, not forecasts; capital-gains tax is not included."]
    if b["to_debate"]:
        warnings.append(f"Not yet fully checked: {', '.join(b['to_debate'])}. Their trades are left out until their debate passes.")
    if any(c.not_recommended_reason for c in b["cands"]):
        warnings.append("Some candidate portfolios are not recommended: " + "; ".join(f"{c.kind}: {c.not_recommended_reason}" for c in b["cands"]
                                                                                       if c.not_recommended_reason) + ".")
    status = "final" if not b["to_debate"] else "preliminary"
    return PortfolioPlan(plan_id=portfolio_plan_id(req, views, a.src, s), as_of=req.as_of, risk_level=a.level, goal=a.goal, horizon=req.horizon,
                         review=req.review, price_source=a.src, status=status, final=status == "final", to_debate=b["to_debate"], trade_sizes=b["sizes"],
                         equity_pkr=a.E, cash_pkr=req.cash_pkr, new_cash_pkr=req.new_cash_pkr, holdings=b["rows"], diagnosis=b["diag"],
                         candidates=b["cands"], recommended=b["rec"], recommendation_reason=b["why"], counterfactual=cf,
                         not_scored=list(a.ranking.not_scored), assumptions=assumptions, notes=a.notes, warnings=warnings, trace=a.trace)


def _kind(cands: list[Candidate], rec: str | None) -> str | None:
    return next((c.kind for c in cands if c.id == rec), None)


def _counterfactual(req: PortfolioRequest, data: AdvisorData, views: dict[str, DebateView], s: Settings, memo: dict, shared: dict, a: _Review,
                    b: dict) -> Counterfactual:
    """P3_COUNTERFACTUAL (advisor-plan section 6): the candidates rebuilt (no model) with the HOLDINGS' debates removed, then flipped; the
    destinations' debates are unchanged (as in Q2)."""
    real = _kind(b["cands"], b["rec"])
    held = [t for t in a.held if t in views]
    cases = {}
    for case in ("removed", "flipped"):
        alt = dict(views)
        for t in held:
            if case == "removed":
                alt.pop(t)
            else:
                alt[t] = flipped(views[t])
        if not held:
            k = real
            note = f"no holding has a debate, so there is nothing to {'remove' if case == 'removed' else 'flip'}"
        else:
            _, bb = _build(req, data, alt, s, memo, shared, None)
            k = _kind(bb["cands"], bb["rec"])
            note = f"with the holdings' debates {case} the recommendation is {k or 'none'}"
        cases[case] = CounterfactualCase(case=case, recommended=k, changed=k != real, note=note)
    dep = cases["removed"].changed or cases["flipped"].changed
    if not held:
        note = f"No holding has a debate, so the recommendation ({real or 'none'}) does not depend on one."
    elif dep:
        note = (f"The recommendation ({real or 'none'}) depends on the holdings' debates: removed -> {cases['removed'].recommended or 'none'}, "
                f"flipped -> {cases['flipped'].recommended or 'none'}.")
    else:
        note = (f"The recommendation ({real or 'none'}) does not depend on the holdings' debates: it is the same with them removed and flipped, so "
                f"the rules on prices, not the AI debate, decided it.")
    return Counterfactual(recommended=real, debated_holdings=held, removed=cases["removed"], flipped=cases["flipped"], depends_on_debate=dep, note=note)
