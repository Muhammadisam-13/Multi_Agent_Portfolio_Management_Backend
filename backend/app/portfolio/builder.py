"""The portfolio builder (Prompt 8, D38): profile + holdings + the prices up to as_of + debates  ->  PortfolioSuggestion.

    view = market.as_of(as_of)            frames cut at as_of: the only price data this module ever sees (no look-ahead by construction)
    screen   (no model)                   stale price, at / near the daily limit, a suspected bonus / split break in the window, no ATR, a sector you avoid,
                                          below the level's minimum liquidity, an order too large for the 20-day median traded value
    rank     risk-fit score               0.4 liquidity + 0.3 volatility fit (inside the level's band) + 0.3 diversification (1 - highest correlation with a
                                          holding). NOT a return forecast.
    debate   held stocks first, then the shortlist, MAX_DEBATES in all (DebateSource: stored run first, model only if allowed)
    decide   BUY: final up, not abstained, not contested, confidence >= BUY_CONFIDENCE_MIN, and at least one lot after the caps
             SELL: a held stock at or below its stop, or final down (not abstained, not contested) with confidence >= SELL_CONFIDENCE_MIN
             TRIM: a held stock above the level's weight cap;  HOLD / NO ACTION: everything else, with the reason
    size     sizing.size_buy (risk per trade, daily planned loss, weight, liquidity, cash after the reserve, sector, correlation; lots)
    history  per pick: the base-rate distribution (cites the BASERATE id) and the path walk (target before stop, stop first on a tie)
    simulate block bootstrap of the positions after the actions (simulate.py)
A debate may only change WHETHER a stock is suggested; every return number comes from the stock's own history up to as_of.
"""

import hashlib
import json
import math
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Callable

from app.core.config import Settings
from app.data.tickers import load_universe
from app.portfolio.debates import DebateSource, Lookup, summarize
from app.portfolio.fees import NOT_MODELLED_TAX, fees, round_trip_pct, side_pct
from app.portfolio.market import AsOfView, MarketData
from app.portfolio.paths import baserate_distribution, path_stats, stop_distance_pct
from app.portfolio.risk import RiskParams, params_for
from app.portfolio.schemas import (HORIZONS, SHARIAH_MESSAGE, Action, DebateSummary, Exclusion, HistoryStats, PortfolioStats, PortfolioSuggestion, Profile,
                                   Ranked, Reason)
from app.portfolio.simulate import simulate
from app.portfolio.sizing import size_buy, trim_to_cap
from app.portfolio.wording import banned_hits, feasibility

Progress = Callable[[str, str, int, int], None]          # stage, text, step, total


class SuggestInputError(ValueError):
    """The request cannot be built (horizon not 1/2/5, as_of without data ...); the message says why (the API's 422)."""


def tick_ceil(x: float, tick: float) -> float:
    return round(math.ceil(x / tick - 1e-9) * tick, 6)


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()


@dataclass
class _Pos:
    ticker: str
    sector: str
    quantity: int
    price: float


def _merge_holdings(profile: Profile) -> dict[str, tuple[int, float]]:
    out: dict[str, tuple[int, float]] = {}
    for h in profile.holdings:
        q, p = out.get(h.ticker, (0, 0.0))
        out[h.ticker] = (q + h.quantity, (q * p + h.quantity * h.avg_buy_price) / (q + h.quantity))
    return out


def _corr(view: AsOfView, a: str, b: str, lookback: int) -> float | None:
    r = view.daily_returns([a, b], lookback)
    if len(r) < 20 or a not in r or b not in r:
        return None
    c = r[a].corr(r[b])
    return None if c != c else float(c)


class Builder:
    def __init__(self, profile: Profile, market: MarketData, debates: DebateSource, settings: Settings, *, as_of: date | None = None,
                 horizon: int | None = None, level: str | None = None, max_debates: int | None = None, tickers: list[str] | None = None,
                 progress: Progress | None = None, id_exists: Callable[[str], bool] | None = None):
        self.profile, self.market, self.debates, self.s = profile, market, debates, settings
        self.h = horizon or profile.horizon_days
        if self.h not in HORIZONS:
            raise SuggestInputError(f"horizon_days must be 1, 2 or 5 (daily data only; intraday is not supported), got {self.h}")
        latest = market.latest_date()
        if latest is None:
            raise SuggestInputError(f"snapshot {market.name} has no prices")
        self.as_of = as_of or latest
        if self.as_of > latest:
            raise SuggestInputError(f"as_of {self.as_of} is after the newest price in snapshot {market.name} ({latest}); nothing is fetched to fill the gap")
        self.level = level or settings.faith_level
        self.max_debates = settings.max_debates if max_debates is None else max_debates
        self.tickers = sorted({t.strip().upper() for t in tickers}) if tickers else None
        self.progress = progress or (lambda *a: None)
        if id_exists is None and market.item_ids is not None:
            id_exists = market.item_ids.__contains__
        self.id_exists = id_exists
        if not market.has_day(self.as_of):
            raise SuggestInputError(f"{self.as_of} is not a trading day in snapshot {market.name} (no stock has a price on it); pick a trading day")
        self.risk: RiskParams = params_for(profile.risk_level)
        self.universe = load_universe()
        self.sector = {s.ticker: s.sector for s in self.universe.stocks}
        self.view = market.as_of(self.as_of)
        self.L = settings.history_lookback_days
        self.k = self.risk.stop_atr_mult
        self.lot = settings.lot_size_psx
        self.warnings: list[str] = []

    # --- helpers -----------------------------------------------------------------------
    def ids(self, *built: str, cited: tuple[str, ...] | list[str] = ()) -> list[str]:
        """Evidence ids for a reason. `cited` are the debate's own (checked by the faithfulness layer; cards and derived ids included) and pass
        through; `built` are ids this module constructs (IND, BASERATE) and are kept only if the snapshot holds them."""
        out: list[str] = []
        for c in cited:
            if c and c not in out:
                out.append(c)
        for c in built:
            if c and c not in out and (self.id_exists is None or self.id_exists(c)):
                out.append(c)
        return out

    def ind_id(self, t: str) -> str:
        return f"{t}-IND-{self.as_of.isoformat()}"

    def base_id(self, t: str) -> str:
        return f"{t}-BASERATE-{self.as_of.isoformat()}-H{self.h}"

    def history(self, t: str) -> HistoryStats | None:
        f = self.view.frame(t)
        if f is None or len(f) < self.h + 2:
            return None
        breaks = [e.index for e in self.view.breaks(t)]
        dist = baserate_distribution(f, breaks, self.h, self.L)
        st = self.view.state(t, self.L)
        ref = float(f["close"].iloc[-1])
        rt = round_trip_pct(ref, self.s)
        atr_pct = self.view.indicators(t)["atr_14_pct"].to_numpy()
        ps = path_stats(f, atr_pct, breaks, self.h, self.L, self.k, st.limit_pct, self.profile.target_return_pct + rt, rt)
        bid = self.ids(self.base_id(t))
        return HistoryStats(horizon_days=self.h, window_first=dist.first_date, window_last=dist.last_date, baserate_id=bid[0] if bid else None,
                            n_windows=dist.n_windows, n_left_out=dist.n_left_out, p10_pct=_r(dist.p10_pct), median_pct=_r(dist.p50_pct), p90_pct=_r(dist.p90_pct),
                            mean_pct=_r(dist.mean_pct), share_up=_r(dist.share_up), n_paths=ps.n_paths, share_target_first=_r(ps.share_target_first),
                            share_stop_first=_r(ps.share_stop_first), share_neither=_r(ps.share_neither), mean_net_return_pct=_r(ps.mean_net_return_pct),
                            p10_net_return_pct=_r(ps.p10_net_return_pct), p90_net_return_pct=_r(ps.p90_net_return_pct),
                            mean_adverse_excursion_pct=_r(ps.mean_adverse_excursion_pct), worst_adverse_excursion_pct=_r(ps.worst_adverse_excursion_pct),
                            source=(f"computed from the raw daily prices of snapshot {self.market.name} up to {self.as_of}; "
                                    + (f"the distribution has the same numbers as {bid[0]}" if bid else
                                       "no BASERATE item for this date is in the snapshot, so none is cited")))

    def stop_for(self, ref: float, atr_pct: float, limit_pct: float) -> tuple[float, float]:
        dist_pct = stop_distance_pct(atr_pct, self.k, limit_pct)
        stop = tick_ceil(ref * (1 - dist_pct / 100), self.s.tick_size_pkr)
        return stop, ref - stop

    def target_for(self, ref: float) -> float:
        return tick_ceil(ref * (1 + (self.profile.target_return_pct + round_trip_pct(ref, self.s)) / 100), self.s.tick_size_pkr)

    # --- the build ---------------------------------------------------------------------
    def build(self) -> PortfolioSuggestion:
        s, risk, p = self.s, self.risk, self.profile
        self.progress("screening", "screening the universe", 0, 0)
        held = _merge_holdings(p)
        states = {t: self.view.state(t, self.L) for t in sorted(set(self.universe.tickers()) | set(held) | set(self.tickers or []))}
        held_ref: dict[str, float] = {}
        for t, (q, avg) in held.items():
            st = states[t]
            if st.fresh:
                held_ref[t] = st.close
            else:
                last = self.view.stale_date(t)
                f = self.view.frame(t)
                if f is not None and len(f):
                    held_ref[t] = float(f["close"].iloc[-1])
                    self.warnings.append(f"{t}: no price on {self.as_of}; the last close ({last}) is used for its value")
                else:
                    held_ref[t] = avg
                    self.warnings.append(f"{t}: no price in snapshot {self.market.name}; valued at your average buy price {avg:g} PKR")
        equity = p.capital_pkr + sum(q * held_ref[t] for t, (q, _) in held.items())
        max_stocks = min(p.max_stocks, risk.max_stocks)
        avoid = {x.strip().lower() for x in p.sectors_to_avoid if x.strip()}

        # screening
        exclusions: list[Exclusion] = []
        pool = self.tickers if self.tickers is not None else self.universe.tickers()
        intended = min(risk.max_weight * equity, max(0.0, p.capital_pkr - risk.cash_reserve * equity))
        screened: list[str] = []
        for t in sorted(pool):
            if t in held:
                continue
            reasons: list[tuple[str, str]] = []
            st = states.get(t) or self.view.state(t, self.L)
            if t not in self.sector:
                reasons.append(("unknown", f"{t} is not in the configured universe"))
            if not st.fresh:
                reasons.append(("stale", f"no price on {self.as_of}" + (f" (last price {st.last_date})" if st.last_date else " (no prices in the snapshot)")))
            else:
                if st.limit_proximity not in (0.0, None):
                    reasons.append(("limit", f"closed within {s.price_limit_near_fraction:.0%} of its {st.limit_pct:g} % daily {'upper' if st.limit_proximity > 0 else 'lower'} "
                                             f"price limit on {self.as_of}; it may not trade at a fair price the next day"))
                if st.breaks_in_window:
                    reasons.append(("break", f"a suspected bonus / split break inside the {self.L}-day window: {st.breaks_in_window[-1]}"))
                if st.atr_14 is None or st.atr_14_pct is None:
                    reasons.append(("no_atr", "no ATR(14) on the as-of date, so no stop can be set"))
                if self.sector.get(t, "").lower() in avoid:
                    reasons.append(("sector", f"its sector ({self.sector[t]}) is one you avoid"))
                mv = st.median_value_20
                if mv is None or mv < risk.min_liquidity_pkr:
                    reasons.append(("illiquid", f"20-day median traded value {'unknown' if mv is None else f'{mv:,.0f} PKR'} is below the {risk.level} minimum "
                                                f"of {risk.min_liquidity_pkr:,.0f} PKR"))
                elif intended > 0 and s.liquidity_max_share * mv < intended:
                    reasons.append(("order_too_large", f"an order of about {intended:,.0f} PKR would be more than {s.liquidity_max_share:.0%} of the 20-day "
                                                       f"median traded value ({mv:,.0f} PKR)"))
            if reasons:
                exclusions.append(Exclusion(ticker=t, code=reasons[0][0], reason="; ".join(r for _, r in reasons), evidence_ids=self.ids(self.ind_id(t))))
            else:
                screened.append(t)

        # ranking (risk fit, not a forecast)
        lo_band, hi_band = risk.vol_band
        ranked: list[Ranked] = []
        corr_cache: dict[tuple[str, str], float | None] = {}

        def corr(a: str, b: str) -> float | None:
            key = tuple(sorted((a, b)))
            if key not in corr_cache:
                corr_cache[key] = _corr(self.view, key[0], key[1], self.L)
            return corr_cache[key]

        for t in screened:
            st = states[t]
            liq = min(1.0, (st.median_value_20 or 0) / (10 * risk.min_liquidity_pkr))
            v = st.vol_20d
            vol_fit = 0.0 if v is None else 1.0 if lo_band <= v <= hi_band else max(0.0, 1 - (v - hi_band) / hi_band)
            cs = [c for c in (corr(t, h) for h in held) if c is not None]
            div = 1 - max(0.0, max(cs)) if cs else 1.0
            ranked.append(Ranked(ticker=t, risk_fit=round(0.4 * liq + 0.3 * vol_fit + 0.3 * div, 4), liquidity=round(liq, 4), volatility_fit=round(vol_fit, 4),
                                 diversification=round(div, 4), debated=False))
        ranked.sort(key=lambda r: (-r.risk_fit, r.ticker))

        # debates
        slots = max(0, max_stocks - len(held))
        order = sorted(held) + ([r.ticker for r in ranked] if slots > 0 else [])
        to_debate = order[:self.max_debates]
        if slots == 0 and ranked:
            self.warnings.append(f"you already hold {len(held)} stocks, the most allowed ({max_stocks}); no new stock is suggested")
        lookups: dict[str, Lookup] = {}
        for i, t in enumerate(to_debate, 1):
            self.progress("debating", f"debating {t} {i} of {len(to_debate)}", i, len(to_debate))
            lookups[t] = self.debates.get(t, self.as_of, self.h, self.level)
        for r in ranked:
            r.debated = r.ticker in lookups
        if self.debates.stopped:
            self.warnings.append(f"model calls stopped during this suggestion: {self.debates.stopped}"
                                 + (f" (the daily count resets at {self.debates.resets_at})" if self.debates.resets_at else ""))
        self.progress("sizing", "deciding and sizing", 0, 0)

        actions: list[Action] = []
        positions: dict[str, _Pos] = {t: _Pos(t, self.sector.get(t, "unknown"), q, held_ref[t]) for t, (q, _) in held.items()}
        cash = p.capital_pkr
        trade_fees = 0.0
        daily_limit = p.max_loss_per_day_pct / 100 * p.capital_pkr
        planned_holdings = 0.0

        # held stocks
        for t in sorted(held):
            q, avg = held[t]
            ref = held_ref[t]
            st = states[t]
            lk = lookups.get(t)
            dsum = summarize(lk) if lk else DebateSummary(source="none", reason=f"not debated: MAX_DEBATES is {self.max_debates}")
            stop = None
            if st.atr_14 is not None:                    # the higher of the buy-price stop and a stop trailing the last close (both k x ATR(14))
                stop = tick_ceil(max(avg, ref) - self.k * st.atr_14, s.tick_size_pkr)
                stop = stop if stop > 0 else None
            a = Action(ticker=t, sector=self.sector.get(t, "unknown"), action="HOLD", held_quantity=q, reference_price=ref,
                       reference_label=f"last close on {self.as_of} (as printed by PSX)", stop_price=stop,
                       stop_rule=(f"the higher of your average buy price {avg:g} and the last close {ref:g}, minus {self.k:g} x ATR(14) ({st.atr_14:.2f})"
                                  if stop else None),
                       target_price=self.target_for(ref), target_rule=f"last close + your target {p.target_return_pct:g} % + round-trip fees", debate=dsum)
            weight = q * ref / equity if equity > 0 else 0
            fin = dsum.final_prediction
            ev = self.ids(self.ind_id(t), cited=fin.cited_ids if fin else [])
            if stop is not None and ref <= stop:
                a.action, a.quantity = "SELL", q
                a.reasons.append(Reason(text=f"the last close {ref:g} is at or below the stop {stop:g}", evidence_ids=ev))
            elif fin is not None and dsum.final_direction == "down" and not dsum.contested and fin.confidence >= s.sell_confidence_min:
                a.action, a.quantity = "SELL", q
                a.reasons.append(Reason(text=f"the checked debate expects a fall (confidence {fin.confidence:.2f}, at least {s.sell_confidence_min:g})",
                                        evidence_ids=self.ids(cited=fin.cited_ids)))
            elif weight > risk.max_weight:
                n = trim_to_cap(quantity=q, price=ref, equity=equity, risk=risk, lot=self.lot)
                if n > 0:
                    a.action, a.quantity = "TRIM", n
                    a.reasons.append(Reason(text=f"its weight {weight:.1%} of equity is above the {risk.level} cap of {risk.max_weight:.0%}", evidence_ids=ev))
            if a.action == "HOLD":
                a.reasons.append(Reason(text=self._hold_reason(dsum, weight), evidence_ids=ev))
            if a.action in ("SELL", "TRIM"):
                a.fees = fees("sell", a.quantity, ref, s)
                a.order_value_pkr = round(a.quantity * ref, 2)
                cash += a.quantity * ref - a.fees.total_pkr
                trade_fees += a.fees.total_pkr
                positions[t].quantity -= a.quantity
            if positions[t].quantity > 0 and stop is not None:
                planned_holdings += positions[t].quantity * max(ref - stop, 0.0)
                a.planned_loss_at_stop_pkr = round(positions[t].quantity * max(ref - stop, 0.0), 2)
            a.weight_after = round(positions[t].quantity * ref / equity, 4) if equity > 0 else None
            actions.append(a)

        # candidates, in rank order
        planned_new = 0.0
        n_positions = sum(1 for x in positions.values() if x.quantity > 0)
        for r in ranked:
            t = r.ticker
            if t not in lookups:
                continue
            st = states[t]
            dsum = summarize(lookups[t])
            ref = st.close
            stop, dist = self.stop_for(ref, st.atr_14_pct, st.limit_pct)
            a = Action(ticker=t, sector=self.sector.get(t, "unknown"), action="NO ACTION", reference_price=ref,
                       reference_label=f"last close on {self.as_of} (as printed by PSX)", stop_price=stop,
                       stop_rule=f"last close - {self.k:g} x ATR(14) ({st.atr_14:.2f} PKR, {st.atr_14_pct:.2f} %), at most one day's {st.limit_pct:g} % limit, rounded to the tick",
                       target_price=self.target_for(ref), target_rule=f"last close + your target {p.target_return_pct:g} % + round-trip fees, rounded up to the tick",
                       debate=dsum, risk_fit=r.risk_fit)
            fin = dsum.final_prediction
            why = self._buy_blocker(dsum)
            if why is None and n_positions >= max_stocks:
                why = f"you would hold more than {max_stocks} stocks"
            if why is None:
                sector_value = sum(x.quantity * x.price for x in positions.values() if x.sector == a.sector and x.quantity > 0)
                corr_list = []
                for x in positions.values():
                    if x.quantity <= 0:
                        continue
                    c = corr(t, x.ticker)
                    if c is not None and c > risk.max_correlation:
                        corr_list.append((x.ticker, round(c, 3), x.quantity * x.price))
                size = size_buy(price=ref, stop_distance=dist, capital=p.capital_pkr, equity=equity, cash=cash, risk=risk,
                                max_loss_per_trade_pct=p.max_loss_per_trade_pct, daily_risk_left_pkr=daily_limit - planned_holdings - planned_new,
                                held_value=0.0, sector_value=sector_value, correlated=corr_list, median_value_20=st.median_value_20,
                                liquidity_max_share=s.liquidity_max_share, buy_fee_pct=side_pct("buy", ref, s), lot=self.lot)
                a.caps_shares, a.binding_cap = size.caps, size.binding
                a.warnings += size.notes
                if size.shares <= 0:
                    why = f"sized to 0 shares: the {size.binding} cap leaves no room ({size.caps[size.binding]:.1f} shares before lots)"
                else:
                    a.action, a.quantity = "BUY", size.shares
                    a.fees = fees("buy", size.shares, ref, s)
                    a.order_value_pkr = round(size.shares * ref, 2)
                    a.planned_loss_at_stop_pkr = round(size.shares * dist, 2)
                    cash -= size.shares * ref + a.fees.total_pkr
                    trade_fees += a.fees.total_pkr
                    planned_new += size.shares * dist
                    positions[t] = _Pos(t, a.sector, size.shares, ref)
                    n_positions += 1
                    a.weight_after = round(size.shares * ref / equity, 4)
                    a.reasons.append(Reason(text=(f"the checked debate expects a rise (confidence {fin.confidence:.2f}, at least {s.buy_confidence_min:g}); "
                                                  f"the size is set by the {size.binding} cap"),
                                            evidence_ids=self.ids(self.ind_id(t), self.base_id(t), cited=fin.cited_ids)))
            if why is not None:
                a.reasons.append(Reason(text=why, evidence_ids=self.ids(self.ind_id(t), cited=fin.cited_ids if fin else [])))
            actions.append(a)

        # history per pick
        self.progress("history", "historical windows", 0, 0)
        for a in actions:
            a.history = self.history(a.ticker)
            if a.action in ("BUY", "HOLD") and a.history and a.history.share_target_first is not None:
                if a.history.share_target_first < s.target_unlikely_share:
                    a.warnings.append(f"the target was reached before the stop in only {a.history.share_target_first:.0%} of past windows: unlikely historically")
            if a.action == "BUY":
                a.warnings.append("the stop is a planned exit, not a limit on the loss: a gap or a limit-down day can fill below it")

        # simulation
        self.progress("simulating", "portfolio simulation", 0, 0)
        values = {t: x.quantity * x.price for t, x in positions.items() if x.quantity > 0}
        new = {a.ticker for a in actions if a.action == "BUY"}
        port = PortfolioStats(available=False, positions={t: round(v, 2) for t, v in sorted(values.items())}, equity_pkr=round(equity, 2),
                              cash_after_pkr=round(cash, 2), planned_loss_all_stops_pkr=round(planned_holdings + planned_new, 2), daily_limit_pkr=round(daily_limit, 2))
        if values:
            rets = self.view.daily_returns(list(values), self.L)
            try:
                sim = simulate(rets, values, equity, p.capital_pkr, self.h, draws=s.sim_draws, block=s.sim_block_days, seed=s.sim_seed, fees_now_pkr=trade_fees,
                               exit_fee_pct={t: side_pct("sell", positions[t].price, s) for t in new}, target_pct=p.target_return_pct,
                               max_loss_per_day_pct=p.max_loss_per_day_pct)
            except ValueError as exc:
                sim, port.reason = None, str(exc)
            if sim is not None:
                port = port.model_copy(update=dict(available=True, n_draws=sim.n_draws, n_rows=sim.n_rows, n_distinct_windows=sim.n_distinct_windows,
                                                   n_non_overlapping=sim.n_non_overlapping, first_date=sim.first_date, last_date=sim.last_date,
                                                   block_days=sim.block_days, seed=sim.seed, mean_pct=_r(sim.mean_pct), median_pct=_r(sim.median_pct),
                                                   p10_pct=_r(sim.p10_pct), p90_pct=_r(sim.p90_pct), share_loss=_r(sim.share_loss), p5_pnl_pkr=round(sim.p5_pnl_pkr, 2),
                                                   share_reach_target=_r(sim.share_reach_target), share_days_over_daily_limit=_r(sim.share_days_over_daily_limit),
                                                   worst_day_pct_of_capital=_r(sim.worst_day_pct_of_capital)))
                if sim.share_days_over_daily_limit > 0:
                    self.warnings.append(f"in {sim.share_days_over_daily_limit:.1%} of re-sampled windows one day lost more than your daily limit "
                                         f"({p.max_loss_per_day_pct:g} % of capital = {daily_limit:,.0f} PKR)")
        else:
            port.reason = "no stock is held after these actions: nothing to simulate (cash only)"

        # words
        picks = [{"ticker": a.ticker, "n_paths": a.history.n_paths if a.history else 0, "share_target_first": a.history.share_target_first if a.history else None,
                  "share_stop_first": a.history.share_stop_first if a.history else None, "window_first": a.history.window_first if a.history else None,
                  "window_last": a.history.window_last if a.history else None, "mean_net": a.history.mean_net_return_pct if a.history else None}
                 for a in actions if a.action in ("BUY", "HOLD", "TRIM")]
        ref_any = next((a.reference_price for a in actions if a.reference_price), None)
        text = feasibility(p.target_return_pct, self.h, picks, port.model_dump() if port.available else ({} if not values else None),
                           s.target_unlikely_share, round_trip_pct(ref_any, s) if ref_any else None)
        if p.shariah_only:
            self.warnings.append(SHARIAH_MESSAGE)
        self.warnings.append(NOT_MODELLED_TAX)
        self.warnings.append(f"fees, the lot size ({self.lot} share{'s' if self.lot > 1 else ''}) and the tick ({s.tick_size_pkr:g} PKR) are defaults to confirm "
                             f"against PSX and your broker")
        for a in actions:
            if a.debate and a.debate.template_note:
                self.warnings.append(f"{a.ticker}: {a.debate.template_note}")
        if not any(a.action == "BUY" for a in actions) and lookups:
            self.warnings.append("no stock passed the buy rule this time; holding cash is a valid outcome")

        sug = PortfolioSuggestion(
            suggestion_id=uuid.uuid4().hex, created_at=datetime.now(timezone.utc), as_of=self.as_of, snapshot=self.market.name, horizon_days=self.h,
            level=self.level, max_debates=self.max_debates, risk_level=risk.level, risk_params=risk.as_dict(), profile=p.model_copy(update={"updated_at": None}),
            equity_pkr=round(equity, 2), capital_pkr=p.capital_pkr, actions=actions, exclusions=exclusions, shortlist=ranked, portfolio=port,
            feasibility=text, warnings=self.warnings, assumptions=self.assumptions(equity), model_calls=self.debates.model_calls)
        hits = banned_hits(sug.body())
        if hits:
            sug.warnings.append(f"wording check: {len(hits)} banned phrase(s) found in this suggestion; report this as a bug")
        sug.inputs_sha256 = _sha({"profile": p.model_dump(mode="json", exclude={"updated_at"}), "as_of": self.as_of, "h": self.h, "level": self.level,
                                  "max_debates": self.max_debates, "tickers": self.tickers, "snapshot": self.market.name,
                                  "runs": sorted(lk.run.run_id for lk in lookups.values() if lk.run is not None), "assumptions": sug.assumptions})
        sug.body_sha256 = _sha(sug.body())
        self.progress("done", "suggestion built", 0, 0)
        return sug

    def _hold_reason(self, d: DebateSummary, weight: float) -> str:
        if d.source == "none":
            return f"kept: no debate ({d.reason}); weight {weight:.1%} of equity"
        fin = d.final_prediction
        if d.contested:
            return f"kept: the debate is contested (plain {d.plain_direction}, re-checked {d.retried_direction or d.final_direction})"
        if fin is None or fin.abstained:
            return "kept: the debate abstained (hold: not enough reliable evidence)"
        if d.final_direction == "down":
            return f"kept: the debate expects a fall but its confidence {fin.confidence:.2f} is below {self.s.sell_confidence_min:g}"
        return f"kept: the debate says {d.final_direction} (confidence {fin.confidence:.2f}); adding to a holding is not suggested by this version"

    def _buy_blocker(self, d: DebateSummary) -> str | None:
        if d.source == "none":
            return f"no debate: {d.reason}"
        fin = d.final_prediction
        if fin is None:
            return "the debate has no final prediction"
        if d.contested:
            return f"contested: the plain debate said {d.plain_direction}, the re-checked one {d.retried_direction or d.final_direction}"
        if fin.abstained or fin.direction == "flat":
            return "the debate abstained (hold: not enough reliable evidence)"
        if fin.direction == "down":
            return "the debate expects a fall; short selling is not offered"
        if fin.confidence < self.s.buy_confidence_min:
            return f"the debate expects a rise but its confidence {fin.confidence:.2f} is below BUY_CONFIDENCE_MIN {self.s.buy_confidence_min:g}"
        return None

    def assumptions(self, equity: float) -> dict:
        s = self.s
        return {"capital": "the cash you have available; equity = capital + holdings at the last close", "equity_pkr": round(equity, 2),
                "reference_price": "the last close on as_of as printed by PSX; paper fills are at the next trading day's open",
                "stop": f"{self.k:g} x ATR(14) below the last close, at most one day's price limit, rounded up to the tick",
                "holding_stop": f"the higher of (average buy price, last close) - {self.k:g} x ATR(14); the last close at or below it: SELL", "target": "your target return + round-trip fees above the last close",
                "tie_rule": "stop and target touched on the same day: the stop is assumed first",
                "fees": {"broker_pct": s.fee_broker_pct, "broker_min_per_share_pkr": s.fee_broker_min_per_share_pkr,
                         "sales_tax_on_commission_pct": s.fee_sales_tax_on_commission_pct, "exchange_clearing_pct": s.fee_exchange_clearing_pct,
                         "cvt_pct": s.fee_cvt_pct, "status": "to confirm"},
                "lot_size": self.lot, "tick_size_pkr": s.tick_size_pkr, "liquidity_max_share": s.liquidity_max_share,
                "buy_confidence_min": s.buy_confidence_min, "sell_confidence_min": s.sell_confidence_min, "history_lookback_days": self.L,
                "sim": {"draws": s.sim_draws, "block_days": s.sim_block_days, "seed": s.sim_seed},
                "risk_fit": "0.4 liquidity + 0.3 volatility fit + 0.3 diversification; not a return forecast",
                "held_first": "held stocks are debated first and count toward MAX_DEBATES"}


def _r(x: float | None, d: int = 4) -> float | None:
    return None if x is None else round(float(x), d)


def build_suggestion(profile: Profile, market: MarketData, debates: DebateSource, settings: Settings, **kw) -> PortfolioSuggestion:
    return Builder(profile, market, debates, settings, **kw).build()
