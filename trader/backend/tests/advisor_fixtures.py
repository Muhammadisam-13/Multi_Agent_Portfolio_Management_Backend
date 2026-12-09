"""A realistic synthetic market for the advisor tests (D48): daily returns = beta x a market factor + loading x one of a few sector factors + an
idiosyncratic part, so stocks move together the way listed stocks do (the plain `portfolio_helpers.frame` stocks are nearly independent).
Volatilities (about 20 to 45 % a year), prices and traded values (about PKR 30 million to 900 million a day) are spread like a large-cap market's.
Seeded and deterministic. Daily moves are clipped to +-7 %, inside the price limit, so no bonus / split break is inferred."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from app.data.tickers import IndexInfo, TickerInfo, Universe

END = date(2026, 12, 8)


def realistic_frames(n_stocks: int = 40, days: int = 600, end: date = END, seed: int = 7, n_sectors: int = 6) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    dates = list(pd.bdate_range(end=end, periods=days).date)
    market = rng.normal(0.0003, 0.011, days)
    sectors = rng.normal(0.0, 0.007, (n_sectors, days))
    out = {}
    for i in range(n_stocks):
        beta, load, idio = rng.uniform(0.6, 1.4), rng.uniform(0.5, 1.0), rng.uniform(0.008, 0.022)
        r = np.clip(beta * market + load * sectors[i % n_sectors] + rng.normal(0.0, idio, days), -0.07, 0.07)
        start = rng.uniform(40, 900)
        close = start * np.cumprod(1 + r)
        prev = np.concatenate([[start], close[:-1]])
        open_ = prev * (1 + rng.normal(0, idio / 4, days))
        high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, idio / 2, days)))
        low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, idio / 2, days)))
        value = rng.uniform(30e6, 900e6) * np.exp(rng.normal(0, 0.3, days))          # PKR traded a day
        out[f"R{i:02d}"] = pd.DataFrame({"date": dates, "open": open_.round(2), "high": high.round(2), "low": low.round(2),
                                         "close": close.round(2), "volume": np.round(value / close)})
    return out


def realistic_universe(frames: dict[str, pd.DataFrame], n_debatable: int = 25) -> Universe:
    tickers = sorted(frames)[:n_debatable]
    return Universe(tuple(TickerInfo(t, f"{t} (synthetic)", (t,), "synthetic") for t in tickers), (IndexInfo("KSE100", "KSE-100", "benchmark"),))
