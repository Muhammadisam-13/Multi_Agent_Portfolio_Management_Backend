"""The paper portfolio (Prompt 8, D38): accepting a suggestion places paper orders; the data decides what happened.

Rules (assumptions, documented in docs/portfolio.md):
  * The paper portfolio starts, at the first accepted suggestion, with that suggestion's capital in cash and the profile's holdings at their average buy
    price (dated by their buy date, or "from the profile"). Later accepted suggestions trade on the same paper portfolio; the profile is not changed.
  * An order of a suggestion dated D is filled at the OPEN of the next trading day after D that exists in the data, with fees (fees.py). Until that day
    is in the snapshot the order stays pending. No slippage or market impact is modelled.
  * A buy is cut to what the cash allows at that open (lots); if not even one lot fits it is cancelled, with the reason.
  * Pending orders are filled first (by order date, sells before buys), then every open position with a stop or a target is walked over the later
    daily bars with the shared walker (paths.walk: stop first on a same-day tie, a gap through the stop exits at the open).
  * Idle cash stays in the account and earns nothing. Positions are marked at the last close in the data, with its date.
"""

import math
from datetime import date

from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from app.core.config import Settings
from app.portfolio.fees import fees, side_pct
from app.portfolio.market import MarketData
from app.portfolio.paths import walk
from app.portfolio.schemas import PortfolioSuggestion
from app.portfolio.tables import PaperPortfolioRow, PaperPositionRow, PaperTradeRow, PortfolioRepository, utcnow


class PaperError(ValueError):
    """The request cannot be done (already accepted, nothing to trade ...); the message says why."""


class PaperBook:
    def __init__(self, engine: Engine, market: MarketData, settings: Settings):
        self.engine, self.market, self.s = engine, market, settings
        self.repo = PortfolioRepository(engine)

    def _portfolio(self, s: Session) -> PaperPortfolioRow | None:
        return s.exec(select(PaperPortfolioRow).order_by(col(PaperPortfolioRow.id))).first()

    def accept(self, sug: PortfolioSuggestion) -> dict:
        if self.repo.accepted_at(sug.suggestion_id) is not None:
            raise PaperError(f"suggestion {sug.suggestion_id} was already accepted")
        now = utcnow()
        orders = [a for a in sug.actions if a.action in ("BUY", "SELL", "TRIM") and a.quantity > 0]
        with Session(self.engine) as s:
            pf = self._portfolio(s)
            if pf is None:
                pf = PaperPortfolioRow(created_at=now, start_date=sug.as_of, start_cash_pkr=sug.capital_pkr, cash_pkr=sug.capital_pkr)
                s.add(pf)
                s.commit()
                s.refresh(pf)
                for h in sug.profile.holdings:
                    s.add(PaperPositionRow(portfolio_id=pf.id, ticker=h.ticker, quantity=h.quantity, avg_price=h.avg_buy_price, opened_on=h.buy_date,
                                           source="profile", checked_through=sug.as_of))
            for a in orders:
                s.add(PaperTradeRow(portfolio_id=pf.id, suggestion_id=sug.suggestion_id, ticker=a.ticker, side="buy" if a.action == "BUY" else "sell",
                                    quantity=a.quantity, reason=a.action, order_date=sug.as_of, created_at=now,
                                    stop_price=a.stop_price if a.action == "BUY" else None, target_price=a.target_price if a.action == "BUY" else None))
            s.commit()
        self.repo.mark_accepted(sug.suggestion_id)
        self.update()
        return self.state()

    def update(self) -> None:
        """Fill what the data allows and check stops and targets. Idempotent: running it again with the same data changes nothing."""
        lot = self.s.lot_size_psx
        with Session(self.engine) as s:
            pf = self._portfolio(s)
            if pf is None:
                return
            pending = s.exec(select(PaperTradeRow).where(PaperTradeRow.portfolio_id == pf.id, PaperTradeRow.status == "pending")).all()
            for t in sorted(pending, key=lambda t: (t.order_date, t.side != "sell", t.id)):
                bars = self.market.bars_after(t.ticker, t.order_date, 1)
                if not bars:
                    t.note = f"waiting for the next trading day after {t.order_date} (the data ends {self.market.last_date_of(t.ticker)})"
                    s.add(t)
                    continue
                bar = bars[0]
                if t.side == "buy":
                    per = bar.open * (1 + side_pct("buy", bar.open, self.s) / 100)
                    afford = int(math.floor(pf.cash_pkr / per / lot + 1e-9)) * lot
                    qty = min(t.quantity, afford)
                    if qty <= 0:
                        t.status, t.note = "cancelled", f"not enough cash at the open of {bar.date} ({pf.cash_pkr:,.2f} PKR for one lot at {bar.open:g})"
                        s.add(t)
                        continue
                    f = fees("buy", qty, bar.open, self.s)
                    if qty < t.quantity:
                        t.note = f"cut from {t.quantity} to {qty} shares: the cash at the open of {bar.date} allowed no more"
                    t.quantity, t.status, t.fill_date, t.fill_price, t.fees_pkr = qty, "filled", bar.date, bar.open, f.total_pkr
                    pf.cash_pkr = round(pf.cash_pkr - qty * bar.open - f.total_pkr, 2)
                    s.add(PaperPositionRow(portfolio_id=pf.id, ticker=t.ticker, quantity=qty, avg_price=bar.open, opened_on=bar.date, source="trade",
                                           suggestion_id=t.suggestion_id, stop_price=t.stop_price, target_price=t.target_price))
                else:
                    held = s.exec(select(PaperPositionRow).where(PaperPositionRow.portfolio_id == pf.id, PaperPositionRow.ticker == t.ticker,
                                                                 PaperPositionRow.status == "open").order_by(col(PaperPositionRow.id))).all()
                    have = sum(p.quantity for p in held)
                    qty = min(t.quantity, have)
                    if qty <= 0:
                        t.status, t.note = "cancelled", f"no open paper position in {t.ticker} to sell"
                        s.add(t)
                        continue
                    f = fees("sell", qty, bar.open, self.s)
                    if qty < t.quantity:
                        t.note = f"cut from {t.quantity} to {qty} shares: only {have} held"
                    t.quantity, t.status, t.fill_date, t.fill_price, t.fees_pkr = qty, "filled", bar.date, bar.open, f.total_pkr
                    pf.cash_pkr = round(pf.cash_pkr + qty * bar.open - f.total_pkr, 2)
                    left = qty
                    net = qty * bar.open - f.total_pkr
                    for p in held:                                  # first in, first out
                        take = min(left, p.quantity)
                        if p.source == "profile":                   # a real holding: its proceeds are cash, not paper gain
                            pf.profile_sale_net_pkr = round((pf.profile_sale_net_pkr or 0.0) + net * take / qty, 2)
                        p.quantity -= take
                        left -= take
                        if p.quantity == 0:
                            p.status, p.closed_on, p.exit_price, p.exit_reason = "closed", bar.date, bar.open, t.reason.lower()
                        s.add(p)
                        if left == 0:
                            break
                s.add(t)
            s.commit()
            s.refresh(pf)
            for p in s.exec(select(PaperPositionRow).where(PaperPositionRow.portfolio_id == pf.id, PaperPositionRow.status == "open")).all():
                if p.stop_price is None and p.target_price is None:
                    continue
                first_is_entry = p.checked_through is None
                start = p.opened_on if first_is_entry else p.checked_through
                bars = self.market.bars_after(p.ticker, start, None)
                if first_is_entry:
                    bars = [b for b in self.market.bars_after(p.ticker, _day_before(start), None) if b.date >= start]
                if not bars:
                    continue
                res = walk(bars, p.stop_price, p.target_price, exit_at_end=False, entry_price=p.avg_price, first_is_entry=first_is_entry)
                if res.exit_date is None:
                    p.checked_through = bars[-1].date
                    s.add(p)
                    continue
                f = fees("sell", p.quantity, res.exit_price, self.s)
                s.add(PaperTradeRow(portfolio_id=pf.id, suggestion_id=p.suggestion_id, ticker=p.ticker, side="sell", quantity=p.quantity, status="filled",
                                    reason=res.exit_reason, order_date=res.exit_date, created_at=utcnow(), fill_date=res.exit_date,
                                    fill_price=res.exit_price, fees_pkr=f.total_pkr,
                                    note=("the price opened through the level: filled at the open" if res.exit_reason.endswith("_at_open") else None)))
                pf.cash_pkr = round(pf.cash_pkr + p.quantity * res.exit_price - f.total_pkr, 2)
                p.status, p.closed_on, p.exit_price, p.exit_reason, p.checked_through = "closed", res.exit_date, res.exit_price, res.exit_reason, res.exit_date
                s.add(p)
            s.add(pf)
            s.commit()

    def state(self) -> dict:
        with Session(self.engine) as s:
            pf = self._portfolio(s)
            if pf is None:
                return {"exists": False, "note": "no paper portfolio yet: accept a suggestion to start one"}
            pos = s.exec(select(PaperPositionRow).where(PaperPositionRow.portfolio_id == pf.id).order_by(col(PaperPositionRow.id))).all()
            trades = s.exec(select(PaperTradeRow).where(PaperTradeRow.portfolio_id == pf.id).order_by(col(PaperTradeRow.id))).all()
        open_rows, real_rows = [], []
        value = real_value = 0.0
        for p in pos:
            if p.status != "open":
                continue
            last = self.market.last_date_of(p.ticker)
            mark = float(self.market.frame_through(p.ticker, last)["close"].iloc[-1]) if last else p.avg_price
            row = {**p.model_dump(mode="json"), "mark_price": mark, "mark_date": str(last) if last else None, "mark_label": "last close in the data",
                   "value_pkr": round(p.quantity * mark, 2), "unrealised_pkr": round(p.quantity * (mark - p.avg_price), 2)}
            if p.source == "profile":
                real_value += p.quantity * mark
                real_rows.append(row)
            else:
                value += p.quantity * mark
                open_rows.append(row)
        # Paper equity = paper cash + paper positions, less what the sale of real holdings put into the cash. The real holdings are shown apart.
        sale_net = pf.profile_sale_net_pkr or 0.0
        equity = pf.cash_pkr + value - sale_net
        return {"exists": True, "portfolio": pf.model_dump(mode="json"), "cash_pkr": round(pf.cash_pkr, 2), "positions_value_pkr": round(value, 2),
                "equity_pkr": round(equity, 2), "paper_gain_pkr": round(equity - pf.start_cash_pkr, 2) + 0.0,
                "real_sale_proceeds_pkr": round(sale_net, 2), "real_holdings_value_pkr": round(real_value, 2), "real_holdings": real_rows,
                "data_through": str(self.market.latest_date()), "snapshot": self.market.name,
                "open_positions": open_rows,
                "closed_positions": [p.model_dump(mode="json") for p in pos if p.status != "open" and p.source != "profile"],
                "trades": [t.model_dump(mode="json") for t in trades],
                "rules": "orders fill at the next trading day's open with fees; stops and targets are checked on later daily highs and lows, stop first "
                         "on a tie; idle cash earns nothing; no slippage, market impact or capital-gains tax"}


def _day_before(d: date) -> date:
    from datetime import timedelta
    return d - timedelta(days=1)
