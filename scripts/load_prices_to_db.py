"""Copy the local price cache (data/cache/prices/*.csv + .json) into evidence.prices (decision D23). Safe to re-run (upsert).

    venv\\Scripts\\python.exe scripts\\load_prices_to_db.py --dry-run   # validates the cache, no connection
    venv\\Scripts\\python.exe scripts\\load_prices_to_db.py             # needs MIZAN_WRITER_DATABASE_URL (the writer URL)

Run it from the backend folder; MIZAN_WRITER_DATABASE_URL is read from the environment, else from .env. Never printed.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from api.config import Settings  # noqa: E402
from mizan.data.evidence_db import EvidenceDbError, load_prices_to_db, price_cache_rows  # noqa: E402
from setup_supabase_evidence import read_env_file, setting  # noqa: E402

WRITER_ENV = "MIZAN_WRITER_DATABASE_URL"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--cache-dir", default=str(Settings().cache_dir))
    p.add_argument("--env-file", default=".env")
    p.add_argument("--dry-run", action="store_true", help="validate the cache and show what would be loaded; no connection")
    args = p.parse_args(argv)
    try:
        if args.dry_run:
            print("DRY RUN: no connection is made. Would upsert:")
            result = {t: (len(r), r[0][1], r[-1][1]) for t, r in price_cache_rows(args.cache_dir).items()}
        else:
            url = setting(WRITER_ENV, read_env_file(Path(args.env_file), (WRITER_ENV,)))
            if not url:
                print(f"error: {WRITER_ENV} is not set (the writer URL).", file=sys.stderr)
                return 1
            result = load_prices_to_db(args.cache_dir, url)
            print("evidence.prices now holds:")
    except EvidenceDbError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for ticker, (n, first, last) in sorted(result.items()):
        print(f"  {ticker:6} {n:6} rows  {first} .. {last}")
    print(f"  total {sum(v[0] for v in result.values())} rows, {len(result)} tickers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
