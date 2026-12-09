"""Which evidence /suggest's debates read (the configured Mizan store when EVIDENCE_SOURCE=mizan), and that a stored run is reused only on the same
evidence (its bundle_hash equals the current bundle's) and only if it was made with no question. Advisor B1 follow-up. FakeLLM only, no network."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.portfolio import get_market, get_store_factory, get_suggest_llm
from app.core.config import get_settings
from app.evidence.store import EvidenceStore, EvidenceStoreError
from app.llm import FakeLLM
from app.main import create_app
from app.portfolio.debates import DebateSource, bundle_key
from app.schemas import EvidenceItem
from tests.debate_helpers import AS_OF, dsettings, make_debate_store
from tests.mizan_bridge_helpers import bsettings, write_mizan_snapshot
from tests.portfolio_helpers import debate_repo, market, pred, psettings, run_with, store_runs
from tests.test_debate import scripted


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


# --- a stored run is reused only on the same evidence (bundle_hash) --------------------------------------------------------------------------------
EXTRA = EvidenceItem(id="OGDC-ANN-2026-10-28-new", ticker="OGDC", source="psx_announcement", kind="announcement", date=AS_OF - timedelta(days=2),
                     text="OGDC announced a new discovery (an item only the newer snapshot has).")


def renamed(store, name, extra=()):
    """Another snapshot: the same items (plus `extra`) under another name."""
    return EvidenceStore(list(store.index) + list(extra), store.signals, name, {}, store.summary_lookback_days)


@pytest.fixture
def env(tmp_path):
    a = renamed(make_debate_store(tmp_path / "store"), "mizan:demo-v3")
    s = dsettings(tmp_path)
    return s, debate_repo(s), a


def stored_run(repo, bundle_hash, snapshot, question=None, created=None):
    run = run_with("OGDC", pred("OGDC", "up", 0.8), pred("OGDC", "up", 0.8), as_of=AS_OF, created=created).model_copy(
        update={"bundle_hash": bundle_hash, "snapshot": snapshot, "question": question})
    store_runs(repo, run)
    return run


def test_a_run_stored_on_another_snapshot_is_not_reused_and_the_same_snapshot_is(env):
    s, repo, v3 = env
    v5 = renamed(v3, "mizan:demo-v5", [EXTRA])
    key3, key5 = bundle_key(lambda: v3, s), bundle_key(lambda: v5, s)
    assert key3("OGDC", AS_OF, 2) != key5("OGDC", AS_OF, 2)
    run = stored_run(repo, key3("OGDC", AS_OF, 2), "mizan:demo-v3")

    same = DebateSource(repo, s, None, stored_only=True, evidence_key=key3).get("OGDC", AS_OF, 2, "L1")
    assert same.source == "stored" and same.run.run_id == run.run_id

    src = DebateSource(repo, s, None, stored_only=True, evidence_key=key5)
    other = src.get("OGDC", AS_OF, 2, "L1")
    assert other.source == "none" and other.run is None and src.rejected_other_evidence == 1
    assert "made on other evidence (snapshot mizan:demo-v3" in other.reason


def test_identical_evidence_under_a_new_snapshot_name_is_the_same_evidence(env):
    s, repo, v3 = env
    run = stored_run(repo, bundle_key(lambda: v3, s)("OGDC", AS_OF, 2), "mizan:demo-v3")
    copy = renamed(v3, "mizan:demo-v5")                                            # demo-v5 holds demo-v3's items byte for byte
    hit = DebateSource(repo, s, None, stored_only=True, evidence_key=bundle_key(lambda: copy, s)).get("OGDC", AS_OF, 2, "L1")
    assert hit.source == "stored" and hit.run.run_id == run.run_id


def test_a_run_without_a_bundle_hash_or_unreadable_evidence_is_not_reused(env):
    s, repo, v3 = env
    stored_run(repo, "", "")
    src = DebateSource(repo, s, None, stored_only=True, evidence_key=bundle_key(lambda: v3, s))
    lk = src.get("OGDC", AS_OF, 2, "L1")
    assert lk.source == "none" and "snapshot unknown" in lk.reason
    lk = DebateSource(repo, s, None, stored_only=True, evidence_key=bundle_key(lambda: None, s)).get("OGDC", AS_OF, 2, "L1")
    assert lk.source == "none" and "could not be read" in lk.reason and "no evidence store" in lk.reason


def test_without_an_evidence_key_the_old_rule_applies(env):
    s, repo, _ = env
    run = stored_run(repo, "", "")
    assert DebateSource(repo, s, None, stored_only=True).get("OGDC", AS_OF, 2, "L1").run.run_id == run.run_id


def test_a_real_pipeline_run_is_stamped_with_the_same_hash_the_key_computes(tmp_path):
    """FakeLLM through the real faithful pipeline: reused on its own snapshot, not on a snapshot with one more item."""
    v3 = renamed(make_debate_store(tmp_path / "store"), "mizan:demo-v3")
    s = dsettings(tmp_path)
    repo = debate_repo(s)
    llm = FakeLLM(scripted(v3, tmp_path))
    first = DebateSource(repo, s, llm, store_factory=lambda: v3, evidence_key=bundle_key(lambda: v3, s)).get("OGDC", AS_OF, 2, "L0")
    assert first.source == "new" and first.run.snapshot == "mizan:demo-v3"
    again = DebateSource(repo, s, None, stored_only=True, evidence_key=bundle_key(lambda: v3, s)).get("OGDC", AS_OF, 2, "L0")
    assert again.source == "stored" and again.run.run_id == first.run.run_id and len(llm.calls) == 3
    v5 = renamed(v3, "mizan:demo-v5", [EXTRA])
    later = DebateSource(repo, s, None, stored_only=True, evidence_key=bundle_key(lambda: v5, s)).get("OGDC", AS_OF, 2, "L0")
    assert later.source == "none" and "other evidence" in later.reason


def test_post_suggest_checks_the_evidence_of_stored_runs(tmp_path):
    """Through the API: no override of get_evidence_key, the store factory gives the current snapshot."""
    s = dsettings(tmp_path)
    v3 = renamed(make_debate_store(tmp_path / "store"), "mizan:demo-v3")
    v5 = renamed(v3, "mizan:demo-v5", [EXTRA])
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    m = market(s)
    app.dependency_overrides[get_market] = lambda: m
    app.dependency_overrides[get_suggest_llm] = lambda: None
    current = {"store": v5}
    app.dependency_overrides[get_store_factory] = lambda: (lambda: current["store"])
    api = TestClient(app)
    stored_run(debate_repo(s), bundle_key(lambda: v3, s)("OGDC", AS_OF, 2), "mizan:demo-v3")
    api.put("/profile", json={"capital_pkr": 1_000_000, "horizon_days": 2, "target_return_pct": 0.5, "max_loss_per_trade_pct": 1.0,
                              "max_loss_per_day_pct": 2.0, "risk_level": "moderate", "max_stocks": 5, "holdings": []})

    def ogdc_debate():
        r = api.post("/suggest", json={"as_of": str(AS_OF), "tickers": ["OGDC"]})
        assert r.status_code == 200, r.text
        done = app.state.jobs.wait(r.json()["job"]["job_id"], 20)
        assert done.status == "done", done.error
        sug = api.get(f"/suggestions/{done.suggestion_id}").json()["suggestion"]
        return next(a for a in sug["actions"] if a["ticker"] == "OGDC")["debate"]

    d = ogdc_debate()
    assert d["source"] == "none" and "other evidence (snapshot mizan:demo-v3" in d["reason"]
    current["store"] = v3
    s2 = s.model_copy(update={"max_debates": 2})                                    # another request key, so the stored suggestion is not returned
    app.dependency_overrides[get_settings] = lambda: s2
    d = ogdc_debate()
    assert d["source"] == "stored"


# --- a run made with a question is never reused by /suggest (it runs the plain debate) -----------------------------------------------------------------
def test_a_same_hash_run_with_a_question_is_not_reused_and_one_without_is(env):
    s, repo, v3 = env
    key = bundle_key(lambda: v3, s)
    h = key("OGDC", AS_OF, 2)
    asked = stored_run(repo, h, "mizan:demo-v3", question="Will the new discovery lift OGDC?")
    src = DebateSource(repo, s, None, stored_only=True, evidence_key=key)
    lk = src.get("OGDC", AS_OF, 2, "L1")
    assert lk.source == "none" and "made with a question" in lk.reason and "plain debate" in lk.reason
    assert src.rejected_question == 1 and src.rejected_other_evidence == 0

    earlier = datetime.now(timezone.utc) - timedelta(hours=1)
    plain = stored_run(repo, h, "mizan:demo-v3", created=earlier)              # older than the asked run: the asked one must not win as "newest"
    src = DebateSource(repo, s, None, stored_only=True, evidence_key=key)
    lk = src.get("OGDC", AS_OF, 2, "L1")
    assert lk.source == "stored" and lk.run.run_id == plain.run_id != asked.run_id and src.rejected_question == 1


def test_a_blank_question_counts_as_no_question_and_the_rule_holds_without_an_evidence_key(env):
    s, repo, _ = env
    stored_run(repo, "", "", question="What about dividends?")
    lk = DebateSource(repo, s, None, stored_only=True).get("OGDC", AS_OF, 2, "L1")
    assert lk.source == "none" and "made with a question" in lk.reason
    blank = stored_run(repo, "", "", question="   ", created=datetime.now(timezone.utc) - timedelta(hours=1))
    assert DebateSource(repo, s, None, stored_only=True).get("OGDC", AS_OF, 2, "L1").run.run_id == blank.run_id


def test_both_skip_reasons_are_given(env):
    s, repo, v3 = env
    stored_run(repo, "f" * 64, "mizan:demo-v2")
    stored_run(repo, bundle_key(lambda: v3, s)("OGDC", AS_OF, 2), "mizan:demo-v3", question="Is the dividend safe?")
    lk = DebateSource(repo, s, None, stored_only=True, evidence_key=bundle_key(lambda: v3, s)).get("OGDC", AS_OF, 2, "L1")
    assert lk.source == "none" and "1 stored run(s) not used: made with a question" in lk.reason
    assert "1 stored run(s) not used: made on other evidence (snapshot mizan:demo-v2" in lk.reason
