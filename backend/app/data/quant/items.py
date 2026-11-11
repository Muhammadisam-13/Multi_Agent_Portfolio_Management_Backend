"""Indicator summary items: one per ticker per trading day, kind "indicator".

`value` is the close; `values` holds every indicator that could be computed (named numbers, see indicators.py); the
text names the source and the date and repeats the numbers, so an agent can quote either. Computed from rows dated on or
before the item's own date only.
"""

from datetime import date

import pandas as pd

from app.data.quant.corporate_actions import find_events
from app.data.quant.indicators import IndicatorParams, compute_indicators
from app.data.quant.limits import limits_for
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
    ordered = df.sort_values("date").reset_index(drop=True)
    events = find_events(ordered, limits_for(ordered["date"], params.limit_pct, params.limit_schedule),
                         params.jump_tolerance_pct, params.adjust_residual_pct)
    row_of = {d: i for i, d in enumerate(ordered["date"])}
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
        for e in events:        # events up to this row only: nothing later is known on this date
            if e.index <= row_of[d] < e.index + params.year_n:
                if e.matched:
                    flags.append(f"series adjusted by inferred factor {e.factor:g} for the break on {e.date.isoformat()} (earlier prices "
                                 f"divided by it, volume multiplied; {e.raw_move_pct:+.2f}% as printed, {e.residual_pct:+.2f}% after "
                                 f"adjusting; the close above is the raw printed close)")
                else:
                    flags.append(f"a suspected unadjusted bonus/split break on {e.date.isoformat()} ({e.raw_move_pct:+.2f}% as printed; "
                                 f"{e.reason}) is NOT adjusted, so indicators whose window crosses it are left out")
        if params.limit_schedule is not None and d < params.limit_schedule.first_start:
            flags.append(f"the price limit before {params.limit_schedule.first_start.isoformat()} is not in the configured schedule; "
                         f"the earliest configured value was used")
        if "rel_strength_20d" not in values:
            flags.append("no KSE-100 series available, relative strength not computed")
        text = (f"{symbol} indicators on {d.isoformat()}, computed by FaithfulTrader from {source} daily prices up to and including "
                f"that date (close as printed; a bonus or split break that matches a clean ratio is back-adjusted by an inferred factor inside the "
                f"calculations, cash dividends are never adjusted): " + "; ".join(parts) + "."
                + (" Flags: " + "; ".join(flags) + "." if flags else ""))
        items.append(EvidenceItem(
            id=f"{symbol}-IND-{d.isoformat()}", ticker=symbol, source=f"computed from {source}", source_url=source_url,
            kind="indicator", date=d, value=values["close"], values=values, text=text))
    return items
