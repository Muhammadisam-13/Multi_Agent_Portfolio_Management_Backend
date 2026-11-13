"""Base-rate items: how large the h-day price move of a stock has been, as an empirical distribution (Prompt 6, step 1, D34).

One item per ticker per trading day per horizon h in (1, 2, 5), kind "indicator", id `<TICKER>-BASERATE-<date>-H<h>`. It describes the
close-to-close returns over h trading days of the LAST 250 TRADING DAYS up to and including the item's date: every window (j, j + h) whose
two closes both lie inside those 250 rows. Agents and the judge take their ranges from it instead of inventing them.

Rules (every one is an assumption, written down in D34):
  * Closes are the raw closes PSX printed. A window that crosses ANY detected break (a close-to-close move beyond the day's price limit plus the
    tolerance, `corporate_actions.find_events`) is left out, matched to a clean bonus/split ratio or not: no inferred factor enters the
    distribution. The text says how many windows were left out.
  * Percentiles are linear-interpolated (numpy), the standard deviation is the sample one (ddof = 1), "share up" is the share of windows with a
    return strictly above zero. Windows overlap (h > 1), so they are not independent draws; the text says so.
  * Price returns only: cash dividends are not added, fees are not taken off.
  * Fewer than `MIN_WINDOWS` usable windows: no item for that date and horizon (a distribution of a handful of windows is not a base rate).
  * Causal: an item depends only on rows up to and including its own date (a break is known on its own date), so appending later prices never
    changes an earlier item.
The text spells out every number, because the context renderer does not repeat the named numbers of an indicator item.
"""

import re
from datetime import date

import numpy as np
import pandas as pd

from app.data.quant.corporate_actions import find_events
from app.data.quant.indicators import IndicatorParams
from app.data.quant.limits import limits_for
from app.schemas import EvidenceItem

HORIZONS = (1, 2, 5)
LOOKBACK_DAYS = 250
MIN_WINDOWS = 20
BASERATE_ID = re.compile(r"^([A-Z0-9]+)-BASERATE-(\d{4}-\d{2}-\d{2})-H(\d+)$")


def is_baserate(item: EvidenceItem) -> bool:
    return item.kind == "indicator" and BASERATE_ID.match(item.id) is not None


def horizon_of(item: EvidenceItem) -> int | None:
    m = BASERATE_ID.match(item.id)
    return int(m.group(3)) if m else None


def window_returns(close: np.ndarray, break_rows: list[int], h: int) -> np.ndarray:
    """Return of window (j, j + h) in percent for every j with j + h < len(close); NaN where the window crosses a break (a break at row e sits
    between rows e - 1 and e, so it is crossed when j < e <= j + h)."""
    n = len(close)
    out = np.full(max(n - h, 0), np.nan)
    if n <= h:
        return out
    out[:] = (close[h:] / close[:-h] - 1.0) * 100.0
    for e in break_rows:
        lo, hi = max(e - h, 0), min(e - 1, len(out) - 1)        # j in [e - h, e - 1]
        if lo <= hi:
            out[lo:hi + 1] = np.nan
    return out


def baserate_items(symbol: str, df: pd.DataFrame, source: str, source_url: str | None, start: date | None, end: date | None,
                   params: IndicatorParams, horizons: tuple[int, ...] = HORIZONS, lookback: int = LOOKBACK_DAYS,
                   min_windows: int = MIN_WINDOWS) -> list[EvidenceItem]:
    """Base-rate items for every trading day in [start, end] of the full history `df` (oldest first, raw closes)."""
    symbol = symbol.upper()
    ordered = df.sort_values("date").reset_index(drop=True)
    close = ordered["close"].to_numpy(dtype=float)
    dates = list(ordered["date"])
    events = find_events(ordered, limits_for(ordered["date"], params.limit_pct, params.limit_schedule), params.jump_tolerance_pct,
                         params.adjust_residual_pct)
    breaks = [e.index for e in events]
    rets = {h: window_returns(close, breaks, h) for h in horizons}
    items = []
    for i, d in enumerate(dates):
        if (start is not None and d < start) or (end is not None and d > end):
            continue
        lo = max(0, i - lookback + 1)                           # the 250 closes lo .. i
        for h in horizons:
            if i - h < lo:
                continue
            block = rets[h][lo:i - h + 1]                       # windows j in [lo, i - h]
            usable = block[~np.isnan(block)]
            if len(usable) < min_windows:
                continue
            p10, p50, p90 = (float(x) for x in np.percentile(usable, [10, 50, 90]))
            std = float(np.std(usable, ddof=1))
            share_up = float((usable > 0).mean() * 100.0)
            left_out = int(len(block) - len(usable))
            n_rows = i - lo + 1
            note = (f"; {left_out} windows crossing a suspected bonus/split break were left out" if left_out else "")
            text = (f"{symbol} base rate on {d.isoformat()} for {h} trading day{'s' if h > 1 else ''}: the distribution of {h}-day price returns "
                    f"(close to close, closes as printed by PSX, before fees, cash dividends not added) over the last {n_rows} trading days "
                    f"({dates[lo].isoformat()} to {d.isoformat()}), {len(usable)} windows{note}. "
                    f"10th percentile {p10:+.2f}%, median {p50:+.2f}%, 90th percentile {p90:+.2f}%, standard deviation {std:.2f}%, "
                    f"share of up windows {share_up:.1f}%. Windows overlap, so they are not independent. "
                    f"This is how large moves have been, not a forecast. Computed by FaithfulTrader from {source} daily closes up to and including that date.")
            items.append(EvidenceItem(
                id=f"{symbol}-BASERATE-{d.isoformat()}-H{h}", ticker=symbol, source=f"computed from {source}", source_url=source_url,
                kind="indicator", date=d, text=text, value=round(p50, 4),
                values={"horizon_days": float(h), "p10_pct": round(p10, 4), "p50_pct": round(p50, 4), "p90_pct": round(p90, 4),
                        "std_pct": round(std, 4), "share_up_pct": round(share_up, 4), "n_windows": float(len(usable)),
                        "n_left_out": float(left_out), "lookback_days": float(n_rows)},
                details={"window_first": dates[lo].isoformat(), "window_last": d.isoformat(), "horizon_days": h}))
    return items
