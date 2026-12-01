"""Trading fees per side (D38). Every rate is a setting with a conservative default marked TO CONFIRM (backend/.env.example, docs/portfolio.md).

    commission   = max(value x FEE_BROKER_PCT, shares x FEE_BROKER_MIN_PER_SHARE_PKR)
    sales tax    = commission x FEE_SALES_TAX_ON_COMMISSION_PCT
    exchange     = value x FEE_EXCHANGE_CLEARING_PCT          (exchange, clearing and depository charges together)
    CVT          = value x FEE_CVT_PCT, on purchases only     (capital value tax)
Capital-gains tax is NOT modelled (it depends on the holder and the holding period); every suggestion says so.
"""

import math

from pydantic import BaseModel, ConfigDict

from app.core.config import Settings

NOT_MODELLED_TAX = "Capital-gains tax is not modelled: returns are before it."


class Fees(BaseModel):
    model_config = ConfigDict(extra="forbid")

    side: str                   # buy | sell
    shares: int
    price: float
    value_pkr: float
    commission_pkr: float
    sales_tax_pkr: float
    exchange_clearing_pkr: float
    cvt_pkr: float
    total_pkr: float
    note: str = "fee rates are defaults TO CONFIRM with your broker; capital-gains tax not included"


def _r(x: float) -> float:
    return round(x + 0.0, 2)


def fees(side: str, shares: int, price: float, settings: Settings) -> Fees:
    if side not in ("buy", "sell"):
        raise ValueError(f"side must be buy or sell, got {side!r}")
    shares = int(shares)
    value = shares * price
    commission = max(value * settings.fee_broker_pct / 100, shares * settings.fee_broker_min_per_share_pkr) if shares else 0.0
    tax = commission * settings.fee_sales_tax_on_commission_pct / 100
    exch = value * settings.fee_exchange_clearing_pct / 100
    cvt = value * settings.fee_cvt_pct / 100 if side == "buy" else 0.0
    return Fees(side=side, shares=shares, price=price, value_pkr=_r(value), commission_pkr=_r(commission), sales_tax_pkr=_r(tax),
                exchange_clearing_pkr=_r(exch), cvt_pkr=_r(cvt), total_pkr=_r(commission + tax + exch + cvt))


def side_pct(side: str, price: float, settings: Settings) -> float:
    """Fees of one side in % of the traded value, for a large order (the per-share minimum applies when it is higher)."""
    c = max(settings.fee_broker_pct, settings.fee_broker_min_per_share_pkr / price * 100 if price > 0 else math.inf)
    pct = c * (1 + settings.fee_sales_tax_on_commission_pct / 100) + settings.fee_exchange_clearing_pct
    return pct + (settings.fee_cvt_pct if side == "buy" else 0.0)


def round_trip_pct(price: float, settings: Settings) -> float:
    return side_pct("buy", price, settings) + side_pct("sell", price, settings)
