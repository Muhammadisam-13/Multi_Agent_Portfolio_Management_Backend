"""Position sizing with every cap named (D38).

    risk amount      = MAX_LOSS_PER_TRADE_PCT x capital            (the PLANNED loss at the stop; a gap or a limit-down day can make the real loss larger)
    shares by risk   = risk amount / stop distance (PKR per share)
then the smallest of these caps (each in shares, counted with what is already held):
    daily_loss       the planned stop losses of all new buys together stay within MAX_LOSS_PER_DAY_PCT x capital
    weight           (level's max weight x equity - value already held) / price
    liquidity        LIQUIDITY_MAX_SHARE x 20-day median traded value / price
    cash             (cash - level's cash reserve x equity) / (price x (1 + buy fees))
    sector           (level's sector cap x equity - value already in the sector) / price
    correlation      for every position whose daily returns (last 250 days) correlate above the level's limit: (pair cap x equity - its value - value held) / price
and the result is rounded DOWN to the lot size. The cap that decided is recorded (`binding`).
Equity = cash + holdings at the last close. Capital = the cash the profile says is available (the base of the loss limits).
"""

import math
from dataclasses import dataclass, field

from app.portfolio.risk import RiskParams


@dataclass
class SizeResult:
    shares: int
    binding: str
    caps: dict[str, float]                     # cap name -> shares that cap allows (before lot rounding)
    risk_amount_pkr: float
    planned_loss_at_stop_pkr: float
    notes: list[str] = field(default_factory=list)


def round_down_to_lot(shares: float, lot: int) -> int:
    if shares <= 0 or math.isnan(shares):
        return 0
    return int(math.floor(shares / lot + 1e-9)) * lot


def size_buy(*, price: float, stop_distance: float, capital: float, equity: float, cash: float, risk: RiskParams, max_loss_per_trade_pct: float,
             daily_risk_left_pkr: float, held_value: float, sector_value: float, correlated: list[tuple[str, float, float]], median_value_20: float | None,
             liquidity_max_share: float, buy_fee_pct: float, lot: int) -> SizeResult:
    """`correlated`: (ticker, correlation, value held or planned) of every position above the level's correlation limit."""
    if price <= 0 or stop_distance <= 0:
        raise ValueError("price and stop distance must be positive")
    risk_amount = max_loss_per_trade_pct / 100 * capital
    caps: dict[str, float] = {
        "risk_per_trade": risk_amount / stop_distance,
        "daily_loss": max(daily_risk_left_pkr, 0.0) / stop_distance,
        "weight": (risk.max_weight * equity - held_value) / price,
        "liquidity": (liquidity_max_share * median_value_20 / price) if median_value_20 else 0.0,
        "cash": (cash - risk.cash_reserve * equity) / (price * (1 + buy_fee_pct / 100)),
        "sector": (risk.sector_max_weight * equity - sector_value) / price,
    }
    notes = []
    if correlated:
        per = {t: (risk.pair_max_weight * equity - v - held_value) / price for t, c, v in correlated}
        worst = min(per, key=per.get)
        caps["correlation"] = per[worst]
        notes.append(f"correlated above {risk.max_correlation:g} with {', '.join(f'{t} ({c:.2f})' for t, c, _ in correlated)}; the pair with {worst} is capped at "
                     f"{risk.pair_max_weight:.1%} of equity")
    caps = {k: max(v, 0.0) for k, v in caps.items()}
    binding = min(caps, key=lambda k: (caps[k], k))
    shares = round_down_to_lot(caps[binding], lot)
    if shares == 0 and caps[binding] > 0:
        notes.append(f"the {binding} cap allows {caps[binding]:.1f} shares, less than one lot of {lot}")
    return SizeResult(shares, binding, {k: round(v, 2) for k, v in caps.items()}, round(risk_amount, 2), round(shares * stop_distance, 2), notes)


def trim_to_cap(*, quantity: int, price: float, equity: float, risk: RiskParams, lot: int) -> int:
    """Shares to sell so the position's weight is at most the level's max weight (rounded UP to the lot so the cap holds); 0 if already within it."""
    excess = quantity * price - risk.max_weight * equity
    if excess <= 0:
        return 0
    return min(quantity, int(math.ceil(excess / price / lot - 1e-9)) * lot)
