"""Which evidence /suggest's debates read: the configured Mizan store when EVIDENCE_SOURCE=mizan (advisor B1 follow-up). No model, no network."""

from types import SimpleNamespace

import pytest

from app.api.portfolio import get_store_factory
from app.evidence.store import EvidenceStoreError
from app.main import create_app
from tests.mizan_bridge_helpers import bsettings, write_mizan_snapshot
from tests.portfolio_helpers import psettings


def factory_for(settings):
    return get_store_factory(SimpleNamespace(app=create_app(settings)), settings)


def test_with_evidence_source_mizan_new_suggest_debates_read_the_mizan_store(tmp_path):
    folder = write_mizan_snapshot(tmp_path / "snaps")
    s = bsettings(tmp_path, folder.parent)
    factory = factory_for(s)
    store = factory()
    assert store.snapshot_name == "mizan:bridge-test" and store.has_ticker("OGDC")
    assert factory() is store                                         # the app's cached store (the one POST /debate uses), not a second copy


def test_a_mizan_store_that_cannot_be_loaded_gives_a_readable_error(tmp_path):
    s = bsettings(tmp_path, tmp_path / "no-snapshots")
    with pytest.raises(EvidenceStoreError, match="no usable Mizan snapshot"):
        factory_for(s)()


def test_the_default_still_reads_our_own_snapshot(tmp_path):
    with pytest.raises(EvidenceStoreError):                           # our own snapshot is not in the temp folder: the old path, unchanged
        factory_for(psettings(tmp_path))()
