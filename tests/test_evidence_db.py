"""The database copy of a snapshot: no network, no real database. psycopg is replaced by a tiny in-memory fake that keeps the rows."""
import json
import socket
import sys
import types
from datetime import date
from pathlib import Path

import pytest

from mizan.data import evidence_db
from mizan.data.snapshot import write_snapshot
from mizan.retrieval.bundle import load_items
from mizan.retrieval.store import SnapshotError, SnapshotStore

FIXTURES = Path(__file__).parent / "fixtures" / "evidence_items.jsonl"
URL = "postgresql://u:secret@host:5432/db"


class FakeDb:
    def __init__(self):
        self.snapshots, self.items, self.committed, self.ddl = {}, [], False, 0


class FakeError(Exception):
    sqlstate = None


def make_fake_psycopg(db: FakeDb):
    class Cur:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, params=None):
            self.rows = []
            if sql.startswith("CREATE"):
                db.ddl += 1
            elif "FROM evidence.snapshots WHERE name" in sql and sql.startswith("SELECT 1"):
                self.rows = [(1,)] if params[0] in db.snapshots else []
            elif sql.startswith("INSERT INTO evidence.snapshots"):
                db.snapshots[params[0]] = {"count": params[2], "sha": params[3], "manifest": json.loads(params[6])}
            elif "FROM evidence.snapshots WHERE name" in sql:
                s = db.snapshots.get(params[0])
                self.rows = [(s["count"], s["sha"], s["manifest"])] if s else []
            elif sql.startswith("SELECT id, ticker"):
                self.rows = [r[1:] for r in db.items if r[0] == params[0]]
        def executemany(self, sql, seq): db.items.extend(seq)
        def fetchone(self): return self.rows[0] if self.rows else None
        def fetchall(self): return self.rows

    class Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def cursor(self): return Cur()
        def commit(self): db.committed = True

    return types.SimpleNamespace(connect=lambda url, **kw: Conn(), Error=FakeError)


@pytest.fixture
def db(monkeypatch):
    d = FakeDb()
    monkeypatch.setitem(sys.modules, "psycopg", make_fake_psycopg(d))
    def refuse(*a, **k): raise AssertionError("no network in these tests")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    return d


@pytest.fixture
def folder(tmp_path):
    return write_snapshot(load_items(FIXTURES), tmp_path / "snaps" / "t1")


def test_load_copies_every_item_and_commits(db, folder):
    assert evidence_db.load_snapshot_to_db(folder, URL) == {"name": "t1", "items": 13}
    assert len(db.items) == 13 and db.committed and db.ddl == 3


def test_loading_the_same_name_twice_is_refused(db, folder):
    evidence_db.load_snapshot_to_db(folder, URL)
    with pytest.raises(evidence_db.EvidenceDbError, match="already in the database"):
        evidence_db.load_snapshot_to_db(folder, URL)


def test_a_damaged_snapshot_folder_is_refused_before_any_connection(db, folder):
    (folder / "items.jsonl").write_bytes(b"{}\n")
    with pytest.raises(evidence_db.EvidenceDbError, match="not usable"):
        evidence_db.load_snapshot_to_db(folder, URL)
    assert not db.items


def test_database_store_matches_the_file_store(db, folder):
    evidence_db.load_snapshot_to_db(folder, URL)
    from_files, from_db = SnapshotStore.load(folder), SnapshotStore.from_database("t1", URL)
    assert sorted(i.id for i in from_db.items) == sorted(i.id for i in from_files.items)
    for ticker in ("AAA", "BBB"):
        assert from_db.bundle(ticker, date(2025, 6, 30)) == from_files.bundle(ticker, date(2025, 6, 30))
    assert from_db.summary()["item_count"] == 13 and from_db.name == "t1"


def test_database_store_keeps_the_as_of_and_ticker_rules(db, folder):
    evidence_db.load_snapshot_to_db(folder, URL)
    store = SnapshotStore.from_database("t1", URL)
    bundle = store.bundle("AAA", date(2025, 4, 30))
    assert all(i.date <= date(2025, 4, 30) and i.ticker in ("AAA", "MACRO") for i in bundle.items)


def test_edited_rows_in_the_database_are_refused(db, folder):
    evidence_db.load_snapshot_to_db(folder, URL)
    r = db.items[0]
    db.items[0] = r[:6] + (r[6] + " tampered",)
    with pytest.raises(SnapshotError, match="does not match"):
        SnapshotStore.from_database("t1", URL)


def test_unknown_snapshot_in_the_database_is_a_readable_error(db):
    with pytest.raises(SnapshotError, match="not in the database"):
        SnapshotStore.from_database("nope", URL)


def test_error_messages_never_contain_the_url(db, folder):
    evidence_db.load_snapshot_to_db(folder, URL)
    with pytest.raises(SnapshotError) as e:
        SnapshotStore.from_database("nope", URL)
    assert "secret" not in str(e.value) and "host" not in str(e.value)
