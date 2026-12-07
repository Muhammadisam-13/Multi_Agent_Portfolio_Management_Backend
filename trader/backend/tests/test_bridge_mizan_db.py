"""The bridge reading the Mizan snapshot from the database (D23). The database read is replaced by a fake: no network."""

import pytest

from app.bridge.mizan import BridgeError, load_mizan_store
from tests.mizan_bridge_helpers import AS_OF, FUTURE_ANN, bsettings, mizan_items, write_mizan_snapshot

import mizan.data.evidence_db as evidence_db      # importable: the helpers put the repo root on the path

URL = "postgresql://u:secret@host:5432/db"


def db_settings(tmp_path, snapshots, **extra):
    return bsettings(tmp_path, snapshots).model_copy(update={"mizan_evidence_source": "database", "mizan_database_url": URL, **extra})


@pytest.fixture
def fake_db(monkeypatch):
    calls = []

    def read(name, url):
        calls.append((name, url))
        return mizan_items(), {"created_utc": "2026-10-15T00:00:00+00:00"}

    monkeypatch.setattr(evidence_db, "read_snapshot_from_db", read)
    monkeypatch.setattr(evidence_db, "latest_snapshot_name", lambda url: "bridge-test")
    return calls


def test_the_store_is_built_from_the_database_without_any_snapshot_file(tmp_path, fake_db):
    store = load_mizan_store(db_settings(tmp_path, tmp_path / "empty"))
    assert fake_db and fake_db[0][1] == URL and store.manifest["read_from"] == "database"
    assert store.get("OGDC-ANN-2026-10-01-a1", AS_OF) is not None and store.get(FUTURE_ANN, AS_OF) is None


def test_a_failing_database_falls_back_to_the_files(tmp_path, monkeypatch):
    def fail(name, url):
        raise evidence_db.EvidenceDbError("database error (OperationalError, sqlstate None).")

    monkeypatch.setattr(evidence_db, "read_snapshot_from_db", fail)
    monkeypatch.setattr(evidence_db, "latest_snapshot_name", lambda url: "bridge-test")
    folder = write_mizan_snapshot(tmp_path / "snaps")
    store = load_mizan_store(db_settings(tmp_path, folder.parent))
    assert "read_from" not in store.manifest
    with pytest.raises(BridgeError, match="database: .*files: ") as e:
        load_mizan_store(db_settings(tmp_path, tmp_path / "empty"))
    assert "secret" not in str(e.value)
