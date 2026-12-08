# Evidence schema (D23)

Written 2026-12-06. Lives in the private `evidence` schema of the shared Supabase Postgres; nothing in `public` or the Flutter app's tables is touched.
The DDL is in `mizan/data/evidence_db.py` (`DDL`); the loader creates the tables if missing.

```sql
CREATE TABLE evidence.snapshots (
    name         text PRIMARY KEY,          -- e.g. demo-v3
    created_utc  text,                      -- from manifest.json
    item_count   integer NOT NULL,
    items_sha256 text NOT NULL,             -- sha256 of the jsonl bytes; re-checked on every read
    date_min     date, date_max date,
    manifest     jsonb NOT NULL,            -- the whole manifest.json
    loaded_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE evidence.items (
    snapshot_name text NOT NULL REFERENCES evidence.snapshots(name) ON DELETE CASCADE,
    id text NOT NULL, ticker text NOT NULL CHECK (ticker = upper(ticker)),
    source text NOT NULL, type text NOT NULL, date date NOT NULL, text text NOT NULL,
    PRIMARY KEY (snapshot_name, id)
);
CREATE INDEX items_ticker_date ON evidence.items (snapshot_name, ticker, date);
```

`evidence.prices` (added 2026-12-07; not tied to a snapshot): `ticker`, `date`, `open`, `high`, `low`, `close`, `volume` (nullable), `is_anomaly`,
`source`, `fetched_at`; primary key (`ticker`, `date`). Loaded by `scripts/load_prices_to_db.py` from the price cache; re-running upserts, and an older
cache never overwrites newer rows. The API applies the same window and `as_of` cap to these rows as to the CSV rows.
Since 2026-12-08 it is also extended by `scripts/update_prices.py` (KSE-100, list in the git-ignored `data/kse100.json`): append-only, fetched live
from psxdata, rows newer than each ticker's newest stored date only (`ON CONFLICT DO NOTHING`, no UPDATE or DELETE); overlapping rows are compared
and differences reported, never written. It does not write the local price cache, so `load_prices_to_db.py` and the CSV cache stop at 2026-10-13;
re-running that loader cannot overwrite the appended rows (its cache has no rows after 2026-10-13 and an older `fetched_at`).

- **Fields** of `evidence.items` are exactly the `EvidenceItem` contract (`mizan/schemas.py`). FaithfulTrader's extra fields are not stored; the bridge still converts.
- **Snapshots are immutable**, as on disk: loading a name that exists is refused. A refresh is a new snapshot name.
- **Integrity:** reading back rebuilds the exact `items.jsonl` bytes and compares the sha256 with the stored one; a mismatch is refused.
- **Rules stay in code.** The database does not enforce no-look-ahead or ticker isolation. Use `SnapshotStore.bundle()` (or the API), not raw SQL, to build a bundle.
- **Access:** `mizan_writer` creates and loads; `mizan_reader` has SELECT (default privileges); anon, authenticated and service_role have nothing.
- **No vector column** yet (pgvector is still an open D23 question).

Load: `python scripts/load_snapshot_to_db.py demo-v3` (`--dry-run` verifies the snapshot and prints the SQL). Both loaders need `MIZAN_WRITER_DATABASE_URL` (environment, else `.env`).
Read: `SnapshotStore.from_database(name, url)`, or run the API with `MIZAN_EVIDENCE_SOURCE=database` and `MIZAN_DATABASE_URL` (the reader URL; both are read from the root `.env` too);
if the snapshot cannot be read from the database the API logs why, tries local jsonl files and says `evidence_source: files` in `/health`. Prices have no
such fallback: they answer 503.
