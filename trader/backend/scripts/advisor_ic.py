"""Information coefficient of the advisor's overall fit score (advisor build plan B2 item 6). NOT part of the app; an evaluation script.

For each month-end in the data (the last trading day of each calendar month), the scorebook is built on prices dated on or before that day
(`build_scorebook` cuts them), and every scored stock's overall score for the chosen goal is compared with its return over the NEXT month
(month-end to the next month-end, clean returns as in the scorecard: a bonus / split break counts only its residual move, an unexplained one counts
as no move). The IC of a month is the Spearman rank correlation of the two across stocks, with its sample size n (stocks with both a score and a
next-month return). The summary gives the number of months, the mean IC, its standard deviation and t = mean / (sd / sqrt(months)).

This script uses later prices ON PURPOSE (to grade the score); the app never does. The score is a fit score, not a return forecast; the IC is
reported as it comes out, with n, and is never tuned on.

Inputs (no database access, no network, by design; advisor build plan B2: run on test fixtures only):
    python scripts/advisor_ic.py --synthetic 30 --days 900           # synthetic fixture (tests/portfolio_helpers.frame), seeded
    python scripts/advisor_ic.py --csv-dir <folder>                   # one <TICKER>.csv per stock: date,open,high,low,close,volume
Options: --goal balanced (default) / preserve / income / growth / stability; --risk-level moderate (does not change the score; recorded);
--json <file> writes the rows and summary.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.advisor.goals import check_goal  # noqa: E402
from app.advisor.riskband import to_risk_level  # noqa: E402
from app.advisor.scorecard import growth_index, build_scorebook, clean_returns, overall_score  # noqa: E402
from app.core.config import Settings  # noqa: E402


def month_ends(frames: dict[str, pd.DataFrame]) -> list[date]:
    days = sorted({d for f in frames.values() for d in f["date"]})
    out = []
    for a, b in zip(days, days[1:]):
        if (a.year, a.month) != (b.year, b.month):
            out.append(a)
    return out


def period_return(frame: pd.DataFrame, start: date, end: date, settings: Settings) -> float | None:
    """Clean return from the close on `start` to the close on `end` (both must be trading days of this stock)."""
    f = frame[(frame["date"] >= start) & (frame["date"] <= end)].sort_values("date").reset_index(drop=True)
    if len(f) < 2 or f["date"].iloc[0] != start or f["date"].iloc[-1] != end:
        return None
    r, _, _ = clean_returns(f, settings)
    return float(growth_index(r)[-1] - 1)


def spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = pd.Series(a).rank().to_numpy(), pd.Series(b).rank().to_numpy()
    if np.std(ra) == 0 or np.std(rb) == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def monthly_ic(frames: dict[str, pd.DataFrame], settings: Settings, goal: str = "balanced", risk_level: str = "moderate",
               source: str = "fixture") -> dict:
    g, level = check_goal(goal), to_risk_level(risk_level)
    frames = {t.upper(): f.sort_values("date").reset_index(drop=True) for t, f in frames.items()}
    ends = month_ends(frames)
    rows = []
    for start, end in zip(ends, ends[1:]):
        book = build_scorebook(frames, start, settings, source)
        if not book.universe:
            continue
        scores, rets = [], []
        for t in book.universe:
            s, _ = overall_score(book.families[t], g, settings)
            r = period_return(frames[t], start, end, settings)
            if s is not None and r is not None:
                scores.append(s)
                rets.append(r)
        ic = spearman(scores, rets)
        rows.append({"score_date": start.isoformat(), "return_to": end.isoformat(), "n": len(scores), "ic": None if ic is None else round(ic, 4)})
    ics = [r["ic"] for r in rows if r["ic"] is not None]
    m = len(ics)
    mean = float(np.mean(ics)) if m else None
    sd = float(np.std(ics, ddof=1)) if m >= 2 else None
    t = mean / (sd / math.sqrt(m)) if m >= 2 and sd else None
    return {"goal": g, "risk_level": level, "source": source, "months": m, "mean_ic": None if mean is None else round(mean, 4),
            "sd_ic": None if sd is None else round(sd, 4), "t_stat": None if t is None else round(t, 3),
            "mean_n": round(float(np.mean([r["n"] for r in rows])), 1) if rows else 0, "rows": rows,
            "note": "Spearman IC of the overall fit score vs the next month's return; a fit score, not a forecast; reported as it comes out."}


def synthetic_frames(n_stocks: int, days: int, end: date = date(2026, 12, 8)) -> dict[str, pd.DataFrame]:
    from tests.portfolio_helpers import frame

    return {f"S{i:03d}": frame(1000 + i, n=days, end=end, start=50 + 5 * i, vol=0.008 + 0.0004 * (i % 25), volume=500_000 + 20_000 * i)
            for i in range(n_stocks)}


def csv_frames(folder: Path) -> dict[str, pd.DataFrame]:
    out = {}
    for p in sorted(folder.glob("*.csv")):
        df = pd.read_csv(p)
        df["date"] = [pd.Timestamp(d).date() for d in df["date"]]
        out[p.stem.upper()] = df[["date", "open", "high", "low", "close", "volume"]]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--synthetic", type=int, metavar="N_STOCKS")
    src.add_argument("--csv-dir", type=Path)
    ap.add_argument("--days", type=int, default=900)
    ap.add_argument("--goal", default="balanced")
    ap.add_argument("--risk-level", default="moderate")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    settings = Settings(_env_file=None)          # never reads backend/.env: no database URL can be used here
    if a.synthetic is not None:
        frames, source = synthetic_frames(a.synthetic, a.days), f"synthetic fixture ({a.synthetic} stocks, {a.days} days, seeded)"
    else:
        frames, source = csv_frames(a.csv_dir), f"csv files in {a.csv_dir.name}"
    res = monthly_ic(frames, settings, a.goal, a.risk_level, source)
    print(f"source: {res['source']}; goal {res['goal']}; months {res['months']}; mean n {res['mean_n']}; mean IC {res['mean_ic']}; "
          f"sd {res['sd_ic']}; t {res['t_stat']}")
    for r in res["rows"]:
        print(f"  {r['score_date']} -> {r['return_to']}: n={r['n']} ic={r['ic']}")
    if a.json:
        a.json.write_text(json.dumps(res, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
