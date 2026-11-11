"""One-off comparison of the two price sources on 10 liquid tickers (Prompt 3, decision D22). NOT part of the app.

    python -m app.data.quant.compare_sources --live --out <results.json>

Needs --live (it is the only thing here that talks to PSX, on purpose). Requests are spaced by FETCH_MIN_INTERVAL_S
(default 5 s); a refusal (BlockedError) stops the run and is reported. Fetched histories land in the normal price cache
(data/cache/prices/<source>/), so the later snapshot build is served from it. Measures, per ticker and source: success,
seconds, rows, first/last date, days missing against the union calendar, anomalies, suspected unadjusted jumps; and how
the two sources differ row by row.
"""

import argparse
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from app.core.config import get_settings
from app.data.fetch.client import PoliteClient, Throttle
from app.data.fetch.errors import BlockedError, FetchError
from app.data.quant.indicators import detect_unadjusted_jumps
from app.data.quant.prices import PriceLoader
from app.data.quant.sources import PsxDpsSource, PsxdataSource

TICKERS = ["OGDC", "PPL", "PSO", "HUBC", "LUCK", "ENGRO", "FFC", "MCB", "UBL", "HBL"]
INDEX_PROBES = ["KSE100", "OGTI"]


def summarise(df: pd.DataFrame, calendar: set[date], limit: float, tol: float) -> dict:
    jumps = detect_unadjusted_jumps(df, limit, tol)
    first = df["date"].min()
    window = {d for d in calendar if d >= first}
    missing = sorted(window - set(df["date"]))
    return {
        "rows": len(df), "first": df["date"].min().isoformat(), "last": df["date"].max().isoformat(),
        "missing_days_vs_union_calendar": len(missing), "anomalies": int(df["is_anomaly"].sum()),
        "suspected_unadjusted_jumps": [
            {"date": r.date.isoformat(), "close": r.close, "prev_close": float(df["close"].iloc[i - 1]),
             "move_pct": round((r.close / float(df["close"].iloc[i - 1]) - 1) * 100, 2)}
            for i, r in enumerate(df.itertuples(index=False)) if jumps.iloc[i]],
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--live", action="store_true", help="REQUIRED: allow requests to PSX for this run")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args(argv)
    if not args.live:
        p.error("this script only makes sense live; pass --live explicitly")

    s = get_settings()
    throttle = Throttle(s.fetch_min_interval_s)
    sources = {"psxdata": PsxdataSource(s), "psx_dps": PsxDpsSource(s, client=PoliteClient(s, live=True))}
    loaders = {n: PriceLoader(s, src, live=True, throttle=throttle) for n, src in sources.items()}
    results: dict = {"started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "min_interval_s": s.fetch_min_interval_s,
                     "limit_pct": s.price_limit_pct, "stocks": {}, "indices": {}, "requests": 0}
    frames: dict[str, dict[str, pd.DataFrame]] = {n: {} for n in loaders}

    def stop(exc):
        results["blocked"] = f"{type(exc).__name__}: {exc}"
        args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"STOPPED, PSX refused a request: {exc}", file=sys.stderr)
        return 2

    for name, loader in loaders.items():
        for t in TICKERS:
            rec = results["stocks"].setdefault(t, {})
            t0 = time.monotonic()
            try:
                h = loader.load_history(t, "stock", refresh=True)
                frames[name][t] = h.df
                rec[name] = {"ok": True, "seconds": round(time.monotonic() - t0, 1), "warnings": list(h.warnings)}
            except BlockedError as exc:
                return stop(exc)
            except FetchError as exc:
                rec[name] = {"ok": False, "seconds": round(time.monotonic() - t0, 1), "error": f"{type(exc).__name__}: {exc}"}
            results["requests"] += 1
            print(f"{name:8s} {t:6s} {'ok' if rec[name]['ok'] else 'FAILED'} {rec[name]['seconds']}s", flush=True)

    calendar = {d for fr in frames.values() for df in fr.values() for d in df["date"]}
    for t, rec in results["stocks"].items():
        for name in loaders:
            if rec[name]["ok"]:
                rec[name].update(summarise(frames[name][t], calendar, s.price_limit_pct, s.jump_tolerance_pct))
        a, b = frames["psxdata"].get(t), frames["psx_dps"].get(t)
        if a is not None and b is not None:
            m = a.merge(b, on="date", how="outer", suffixes=("_a", "_b"), indicator=True)
            both = m[m["_merge"] == "both"]
            diff = {c: int(((both[f"{c}_a"] - both[f"{c}_b"]).abs() > 1e-9).sum()) for c in ("open", "high", "low", "close", "volume")}
            rec["difference"] = {"only_psxdata": int((m["_merge"] == "left_only").sum()), "only_psx_dps": int((m["_merge"] == "right_only").sum()),
                                 "rows_in_both": len(both), "rows_differing_by_column": diff}

    # index probes last, so a refusal here cannot cost the stock data above
    for code in INDEX_PROBES:
        for name, loader in loaders.items():
            t0 = time.monotonic()
            try:
                h = loader.load_history(code, "index", refresh=True)
                results["indices"].setdefault(code, {})[name] = {
                    "ok": True, "seconds": round(time.monotonic() - t0, 1), "rows": len(h.df),
                    "first": h.df["date"].min().isoformat(), "last": h.df["date"].max().isoformat(),
                    "has_ohlc": bool(h.df[["open", "high", "low"]].notna().all().all()), "has_volume": bool(h.df["volume"].notna().any())}
            except BlockedError as exc:
                return stop(exc)
            except FetchError as exc:
                results["indices"].setdefault(code, {})[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            results["requests"] += 1
            print(f"{name:8s} {code:6s} {results['indices'][code][name].get('ok')}", flush=True)

    results["finished_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
