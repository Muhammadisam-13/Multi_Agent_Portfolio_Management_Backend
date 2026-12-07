"""Copy a frozen snapshot (data/snapshots/<name>/) into the `evidence` schema (decision D23).

    venv\\Scripts\\python.exe scripts\\load_snapshot_to_db.py demo-v3 --dry-run   # verifies the snapshot, no connection
    venv\\Scripts\\python.exe scripts\\load_snapshot_to_db.py demo-v3             # needs MIZAN_WRITER_DATABASE_URL (the writer URL)

Run it from the backend folder; MIZAN_WRITER_DATABASE_URL is read from the environment, else from .env. Never printed.
A snapshot name that is already in the database is refused, nothing is changed.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from api.config import Settings  # noqa: E402
from mizan.data.evidence_db import DDL, EvidenceDbError, load_snapshot_to_db  # noqa: E402
from mizan.data.snapshot import verify_snapshot  # noqa: E402
from mizan.retrieval.store import resolve_snapshot_folder  # noqa: E402
from setup_supabase_evidence import read_env_file, setting  # noqa: E402

WRITER_ENV = "MIZAN_WRITER_DATABASE_URL"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("snapshot", help="snapshot name under data/snapshots/ (or a path)")
    p.add_argument("--snapshots-dir", default=str(Settings().snapshots_dir))
    p.add_argument("--env-file", default=".env")
    p.add_argument("--dry-run", action="store_true", help="verify the snapshot and print the SQL; no connection")
    args = p.parse_args(argv)
    folder = resolve_snapshot_folder(args.snapshot, args.snapshots_dir)
    try:
        if args.dry_run:
            verify_snapshot(folder)
            print(f"DRY RUN: snapshot '{folder.name}' verified against its manifest. No connection is made. SQL that would run:")
            for s in DDL:
                print(s + ";\n")
            return 0
        url = setting(WRITER_ENV, read_env_file(Path(args.env_file), (WRITER_ENV,)))
        if not url:
            print(f"error: {WRITER_ENV} is not set (the writer URL).", file=sys.stderr)
            return 1
        result = load_snapshot_to_db(folder, url)
    except (EvidenceDbError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"loaded snapshot '{result['name']}': {result['items']} items into evidence.items.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
