"""One low-rate live check of every ticker in the universe (Prompt 3 fix, decision D27). NOT part of the app.

    python -m app.data.quant.verify_universe --live --out <report.json> [--extra ENGROH ...]

For every ticker: the full price history (cache first, else one live request) and the company page (one live request,
kept in data/cache/universe_check/), then it records first date, last date, row count and the company name as the page
shows it. Requests are 5 s apart (FETCH_MIN_INTERVAL_S) through the polite client. A refusal (BlockedError) stops the run
at once; what was checked so far is still written to the report and nothing else is tried.
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import Settings, get_settings
from app.data.fetch.client import PoliteClient, Throttle
from app.data.fetch.dps_session import BASE
from app.data.fetch.errors import BlockedError, FetchError
from app.data.quant.prices import PriceLoader
from app.data.quant.sources import PsxDpsSource
from app.data.tickers import load_universe


def page_facts(html: str) -> dict:
    """What a company page says about itself: title, headings, and the first visible text (for a human to read)."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    named = [el.get_text(" ", strip=True) for el in soup.select("[class*='name'], [class*='Name']")][:6]
    return {"title": soup.title.get_text(strip=True) if soup.title else None,
            "headings": [h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2", "h3"])][:6],
            "named_elements": named, "text_start": text[:700]}


def check(settings: Settings, tickers: list[str], client: PoliteClient, loader: PriceLoader, cache_dir: Path, log=print) -> dict:
    report = {"started_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "min_interval_s": settings.fetch_min_interval_s,
              "stopped_by_refusal": None, "tickers": {}}
    cache_dir.mkdir(parents=True, exist_ok=True)
    for t in tickers:
        rec: dict = {}
        try:
            h = loader.load_history(t)
            rec["history"] = {"first": h.df["date"].min().isoformat(), "last": h.df["date"].max().isoformat(), "rows": len(h.df),
                              "from_cache": h.from_cache, "fetched_utc": h.fetched_utc.isoformat(timespec="seconds"), "warnings": list(h.warnings)}
        except BlockedError as exc:
            report["stopped_by_refusal"] = f"{t}: {exc}"
            log(f"STOP: refused at {t} (history): {exc}")
            return report
        except FetchError as exc:
            rec["history"] = {"error": f"{type(exc).__name__}: {exc}"}
        try:
            html = client.get_text(f"{BASE}/company/{t}")
            (cache_dir / f"{t}.html").write_text(html, encoding="utf-8")
            rec["page"] = page_facts(html)
        except BlockedError as exc:
            report["stopped_by_refusal"] = f"{t}: {exc}"
            report["tickers"][t] = rec
            log(f"STOP: refused at {t} (company page): {exc}")
            return report
        except FetchError as exc:
            rec["page"] = {"error": f"{type(exc).__name__}: {exc}"}
        report["tickers"][t] = rec
        h = rec["history"]
        log(f"{t}: " + (f"{h['rows']} rows {h['first']}..{h['last']}" if "rows" in h else h["error"]) + " | " +
            (str(rec["page"].get("title") or rec["page"].get("error"))[:80]))
    return report


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--live", action="store_true", help="REQUIRED: allow requests to PSX for this run")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--extra", nargs="*", default=[], help="additional symbols to check (candidate replacements)")
    args = p.parse_args(argv)
    if not args.live:
        p.error("this script only makes sense live; pass --live explicitly")
    s = get_settings()
    client = PoliteClient(s, live=True)                  # one client, one throttle: every request is spaced
    loader = PriceLoader(s, PsxDpsSource(s, client=client), live=True, throttle=Throttle(0))
    tickers = load_universe().tickers() + [t.upper() for t in args.extra if t.upper() not in load_universe().tickers()]
    report = check(s, tickers, client, loader, s.data_dir / "cache" / "universe_check")
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"report written to {args.out}")
    return 2 if report["stopped_by_refusal"] else 0


if __name__ == "__main__":
    sys.exit(main())
