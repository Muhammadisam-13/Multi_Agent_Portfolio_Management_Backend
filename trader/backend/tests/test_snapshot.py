# Copied from Multi_Agent_Portfolio_Management_Backend/tests/test_snapshot.py and test_snapshot_verify.py (commit ac2b73f),
# adapted: app.* imports, Pydantic EvidenceItem, kind instead of type, bundle built with our EvidenceBundle.
import hashlib
import json
from datetime import date

import pytest

from app.evidence.snapshot import verify_snapshot, write_snapshot
from app.schemas import EvidenceBundle, EvidenceItem


def item(id, ticker, d):
    return EvidenceItem(id=id, ticker=ticker, source="fake", kind="price", date=d, text=f"text {id}")


ITEMS = [
    item("BBB-1", "BBB", date(2025, 6, 2)),
    item("AAA-2", "AAA", date(2025, 6, 3)),
    item("AAA-1", "AAA", date(2025, 6, 2)),
    item("AAA-FUTURE", "AAA", date(2025, 7, 1)),
]


def test_snapshot_writes_items_and_manifest(tmp_path):
    snap = write_snapshot(ITEMS, tmp_path / "v1", meta={"note": "test"})
    manifest = json.loads((snap / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["item_count"] == 4
    assert manifest["items_by_ticker"] == {"AAA": 3, "BBB": 1}
    assert manifest["items_by_kind"] == {"price": 4}
    assert manifest["date_range"] == ["2025-06-02", "2025-07-01"]
    assert manifest["note"] == "test"
    assert len(manifest["items_sha256"]) == 64


def test_snapshot_is_sorted_and_round_trips_into_a_bundle(tmp_path):
    snap = write_snapshot(ITEMS, tmp_path / "v1")
    loaded = [EvidenceItem.model_validate_json(line) for line in (snap / "items.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [it.id for it in loaded] == ["AAA-1", "AAA-2", "AAA-FUTURE", "BBB-1"]
    as_of = date(2025, 6, 30)
    bundle = EvidenceBundle(ticker="AAA", as_of=as_of, items=tuple(i for i in loaded if i.ticker == "AAA" and i.date <= as_of))
    assert [it.id for it in bundle.items] == ["AAA-1", "AAA-2"]                   # future item excluded


def test_same_items_give_same_hash(tmp_path):
    a = write_snapshot(ITEMS, tmp_path / "a")
    b = write_snapshot(list(reversed(ITEMS)), tmp_path / "b")
    hash_of = lambda p: json.loads((p / "manifest.json").read_text(encoding="utf-8"))["items_sha256"]
    assert hash_of(a) == hash_of(b)


def test_refuses_to_overwrite(tmp_path):
    write_snapshot(ITEMS, tmp_path / "v1")
    with pytest.raises(FileExistsError):
        write_snapshot(ITEMS, tmp_path / "v1")


def test_rejects_duplicate_ids(tmp_path):
    with pytest.raises(ValueError, match="duplicate"):
        write_snapshot(ITEMS + [ITEMS[0]], tmp_path / "v1")


def test_empty_snapshot_has_no_date_range(tmp_path):
    snap = write_snapshot([], tmp_path / "empty")
    assert json.loads((snap / "manifest.json").read_text(encoding="utf-8"))["date_range"] is None


# --- verify ---------------------------------------------------------------------------------------------------

def test_items_file_uses_lf_line_endings_on_every_platform(tmp_path):
    snap = write_snapshot(ITEMS, tmp_path / "v1")
    raw = (snap / "items.jsonl").read_bytes()
    assert b"\r" not in raw
    assert raw.count(b"\n") == len(ITEMS)


def test_verify_accepts_a_fresh_snapshot(tmp_path):
    verify_snapshot(write_snapshot(ITEMS, tmp_path / "v1"))


def test_verify_detects_an_edited_items_file(tmp_path):
    snap = write_snapshot(ITEMS, tmp_path / "v1")
    path = snap / "items.jsonl"
    path.write_bytes(path.read_bytes().replace(b"text AAA-1", b"text CHANGED"))
    with pytest.raises(ValueError, match="does not match manifest"):
        verify_snapshot(snap)


def test_verify_detects_crlf_conversion(tmp_path):
    snap = write_snapshot(ITEMS, tmp_path / "v1")
    path = snap / "items.jsonl"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError, match="CRLF"):
        verify_snapshot(snap)


def test_raw_files_are_hashed_and_checked(tmp_path):
    snap = write_snapshot(ITEMS, tmp_path / "v1", raw_files={"prices/AAA.csv": b"date,close\n2025-06-02,1\n"})
    verify_snapshot(snap)
    (snap / "raw" / "prices" / "AAA.csv").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="raw file"):
        verify_snapshot(snap)


def test_manifest_hash_is_the_sha256_of_the_items_file_bytes(tmp_path):
    snap = write_snapshot(ITEMS, tmp_path / "v1")
    manifest = json.loads((snap / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["items_sha256"] == hashlib.sha256((snap / "items.jsonl").read_bytes()).hexdigest()
