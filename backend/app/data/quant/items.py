"""Indicator summary items: one per ticker per trading day, kind "indicator".

`value` is the close; `values` holds every indicator that could be computed (named numbers, see indicators.py); the
text names the source and the date and repeats the numbers, so an agent can quote either. Computed from rows dated on or
before the item's own date only.
"""

from datetime import date

import pandas as pd

from app.data.quant.indicators import IndicatorParams, compute_indicators
from app.schemas import EvidenceItem

_FMT = [  # (key, label, format)
    ("ret_1d", "1-day return", "{:+.2f}%"), ("ret_5d", "5-day return", "{:+.2f}%"), ("ret_20d", "20-day return", "{:+.2f}%"),
    ("vol_20d", "20-day volatility (daily std)", "{:.2f}%"), ("atr_14", "ATR(14)", "{:.2f} PKR"),
    ("rsi_14", "RSI(14)", "{:.1f}"), ("sma_20_gap_pct", "vs SMA20", "{:+.2f}%"), ("sma_50_gap_pct", "vs SMA50", "{:+.2f}%"),
    ("volume_z_20", "volume z-score vs prior 20 days", "{:+.2f}"), ("median_value_20", "20-day median traded value", "{:,.0f} PKR"),
    ("dist_52w_high_pct", "from 52-week high", "{:+.2f}%"), ("dist_52w_low_pct", "from 52-week low", "{:+.2f}%"),
    ("gap_pct", "overnight gap", "{:+.2f}%"), ("rel_strength_20d", "20-day return minus KSE-100", "{:+.2f} pts"),
]


def _clean(row: pd.Series) -> dict[str, float]:
    return {k: round(float(v), 6) for k, v in row.items() if pd.notna(v)}


def indicator_items(symbol: str, df: pd.DataFrame, benchmark_close: pd.Series | None, source: str, source_url: str | None,
                    start: date | None, end: date | None, params: IndicatorParams) -> list[EvidenceItem]:
    symbol = symbol.upper()
    table = compute_indicators(df, benchmark_close, params)
    items = []
    for d, row in table.iterrows():
        if (start is not None and d < start) or (end is not None and d > end):
            continue
        values = _clean(row)
        parts = [f"close {values['close']:.2f} PKR"] + [
            f"{label} {fmt.format(values[key])}" for key, label, fmt in _FMT if key in values]
        flags = []
        if values.get("limit_proximity") == 1.0:
            flags.append(f"close is within {params.near_fraction:.0%} of the {params.limit_pct:g}% daily UPPER price limit")
        if values.get("limit_proximity") == -1.0:
            flags.append(f"close is within {params.near_fraction:.0%} of the {params.limit_pct:g}% daily LOWER price limit")
        if values.get("jump_20d") == 1.0:
            flags.append("a suspected unadjusted bonus/split jump is inside the last 20 days, so returns, volatility and "
                         "moving averages may be wrong")
        elif values.get("jump_252d") == 1.0:
            flags.append("a suspected unadjusted bonus/split jump is inside the last year, so the 52-week distances may be wrong")
        if "rel_strength_20d" not in values:
            flags.append("no KSE-100 series available, relative strength not computed")
        text = (f"{symbol} indicators on {d.isoformat()}, computed by FaithfulTrader from {source} daily prices up to and including "
                f"that date (prices as printed, not adjusted for bonus or dividends): " + "; ".join(parts) + "."
                + (" Flags: " + "; ".join(flags) + "." if flags else ""))
        items.append(EvidenceItem(
            id=f"{symbol}-IND-{d.isoformat()}", ticker=symbol, source=f"computed from {source}", source_url=source_url,
            kind="indicator", date=d, value=values["close"], values=values, text=text))
    return items
