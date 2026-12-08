"""Write data/kse100_names.json: ticker -> company names for every symbol of data/kse100.json, for build_snapshot --names-file.

    venv\\Scripts\\python.exe scripts\\make_kse100_names.py            # one psxdata request (the symbol list)
    venv\\Scripts\\python.exe scripts\\make_kse100_names.py --dry-run  # show what would be written

Same shape as data/ticker_names.json (which is not changed): a ticker that is already there keeps its names exactly, so a snapshot built with
this file gives those tickers the same results items. The other names are psxdata's (`psxdata.symbols()`, PSX's symbol list). EXTRA_NAMES
adds spellings the results page uses that differ from that list; each was seen on the page. The file is refused if a name maps to two tickers.
The API can serve these tickers with MIZAN_TICKERS_FILE pointing at this file; nothing points at it by default.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mizan.fetcher.results_table import normalize_name  # noqa: E402

LIST_PATH = ROOT / "data" / "kse100.json"
TICKER_NAMES = ROOT / "data" / "ticker_names.json"
OUT = ROOT / "data" / "kse100_names.json"
# results-page spellings that differ from psxdata's symbol list (seen on the cached pages of 2026-10-13 and 2026-12-08)
EXTRA_NAMES = {"GAL": ["Ghandhara Automobile"]}


def build_names(symbols: list[str], existing: dict[str, list[str]], psx_names: dict[str, str],
                extra: dict[str, list[str]] = EXTRA_NAMES) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    missing = []
    for s in symbols:
        if s in existing:
            out[s] = list(existing[s])
            continue
        name = (psx_names.get(s) or "").strip()
        if not name:
            missing.append(s)
            continue
        out[s] = [name] + [n for n in extra.get(s, []) if normalize_name(n) != normalize_name(name)]
    if missing:
        raise ValueError(f"no company name in psxdata's symbol list for {missing}")
    owner: dict[str, str] = {}
    for t, names in out.items():
        for n in names:
            key = normalize_name(n)
            if owner.setdefault(key, t) != t:
                raise ValueError(f"company name {n!r} would map to both {owner[key]} and {t}")
    return out


def psxdata_names() -> dict[str, str]:
    import psxdata
    df = psxdata.symbols(cache=False)
    return dict(zip(df["symbol"].astype(str).str.strip().str.upper(), df["name"].astype(str).str.strip()))


def main(argv=None, fetch=psxdata_names, out_path: Path = OUT, list_path: Path = LIST_PATH, names_path: Path = TICKER_NAMES, out=None) -> int:
    out = out or sys.stdout
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    logging.getLogger("psxdata").setLevel(logging.ERROR)
    symbols = json.loads(list_path.read_text(encoding="utf-8"))["symbols"]
    existing = json.loads(names_path.read_text(encoding="utf-8"))
    try:
        psx_names = fetch()
    except Exception as exc:      # psxdata's errors could carry a URL: the type only
        print(f"error: the symbol list could not be fetched ({type(exc).__name__}); nothing written", file=out)
        return 1
    try:
        names = build_names(symbols, existing, psx_names)
    except ValueError as exc:
        print(f"error: {exc}; nothing written", file=out)
        return 1
    kept = sum(t in existing for t in names)
    print(f"{len(names)} tickers: {kept} from {names_path.name} unchanged, {len(names) - kept} from psxdata; "
          f"extra spellings: { {t: v for t, v in EXTRA_NAMES.items() if t in names} }", file=out)
    if args.dry_run:
        print("DRY RUN: not written", file=out)
    else:
        out_path.write_text(json.dumps(names, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {out_path.name}", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
