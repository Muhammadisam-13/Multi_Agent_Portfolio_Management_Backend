"""Mizan -> FaithfulTrader bridge (D40): conversion, no look-ahead, ticker isolation, MACRO items, stable ids, derived items, Mizan's BM25 in the
debate's context selection, and a debate plus the faithfulness layer run on a Mizan snapshot with a scripted fake model (no network)."""

import json
from datetime import date

import pytest
from pydantic import ValidationError

from app.agents.debate import build_debate_context, run_debate
from app.bridge.mizan import (BridgeError, TYPE_TO_KIND, load_mizan_store, mizan_snapshot_folder, price_numbers, question_tokenizer,
                              to_mizan_item, to_trader_bundle, to_trader_item)
from app.data.quant.baserate import is_baserate
from app.evidence.bundle import build_bundle
from app.evidence.context import select_context
from app.faithfulness.pipeline import run_faithful_debate
from app.llm import FakeLLM
from app.schemas import MACRO
from tests.debate_helpers import bear_arg, bull_arg, judge_dec
from tests.mizan_bridge_helpers import AS_OF, FUTURE_ANN, FUTURE_MACRO, LAST_PRICE, bsettings, mizan_items, write_mizan_snapshot

from mizan.retrieval.bundle import build_bundle as mizan_build_bundle      # importable: the helpers put the repo root on the path
from mizan.schemas import EvidenceItem as MizanItem


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    root = tmp_path_factory.mktemp("mizan-snapshots")
    write_mizan_snapshot(root)
    return root


@pytest.fixture(scope="module")
def store(snap, tmp_path_factory):
    return load_mizan_store(bsettings(tmp_path_factory.mktemp("bridge-store"), snap))


# --- one item ---------------------------------------------------------------------------

def test_every_field_is_kept_and_the_mizan_type_is_recorded():
    m = next(i for i in mizan_items() if i.type == "financial_results")
    t = to_trader_item(m)
    assert (t.id, t.ticker, t.source, t.date, t.text) == (m.id, m.ticker, m.source, m.date, m.text)
    assert t.kind == "filing" and t.market == "PSX" and t.details["mizan_type"] == "financial_results"


def test_every_known_mizan_type_maps_and_an_unknown_one_is_refused():
    for mtype, kind in TYPE_TO_KIND.items():
        tk = MACRO if kind == "macro" else "OGDC"
        assert to_trader_item(MizanItem(f"X-{mtype}", tk, "fake", mtype, date(2026, 1, 2), "text")).kind == kind
    with pytest.raises(BridgeError, match="does not map"):
        to_trader_item(MizanItem("X-1", "OGDC", "fake", "satellite_image", date(2026, 1, 2), "text"))


def test_a_corporate_notice_from_the_results_page_is_a_filing():
    # the shape Mizan's results fetcher writes for a row with no figures (seen in demo-v5)
    m = MizanItem("HGFA-NOTICE-2026-06-29-161405", "HGFA", "psx_financial_announcements", "corporate_notice", date(2026, 6, 29),
                  "HGFA announced on 2026-06-29 at 16:14:05 a corporate notice with no financial figures.")
    t = to_trader_item(m)
    assert t.kind == "filing" and t.details["mizan_type"] == "corporate_notice" and t.text == m.text


def test_price_numbers_are_read_from_mizans_own_price_text():
    p = next(i for i in mizan_items() if i.type == "price" and i.ticker == "OGDC")
    t = to_trader_item(p)
    assert t.kind == "price" and t.value == t.values["close"]
    assert set(t.values) == {"open", "high", "low", "close", "volume"}
    assert f"close {t.values['close']:.2f} PKR" in p.text
    # the short text of Mizan's test fixtures still gives a close
    assert price_numbers("AAA closed at 120.50 PKR, up 1.2% on the day") == {"close": 120.5}
    assert price_numbers("no number here") == {}


def test_round_trip_gives_back_the_mizan_item():
    for m in mizan_items()[:5] + mizan_items()[-6:]:
        assert to_mizan_item(to_trader_item(m)) == m


# --- bundles: the hard rules -----------------------------------------------------------

def test_a_converted_mizan_bundle_keeps_no_look_ahead_and_ticker_isolation():
    b = to_trader_bundle(mizan_build_bundle(mizan_items(), "OGDC", AS_OF))
    ids = b.ids()
    assert FUTURE_ANN not in ids and FUTURE_MACRO not in ids
    assert all(i.date <= AS_OF for i in b.items)
    assert {i.ticker for i in b.items} == {"OGDC", MACRO}
    assert "MACRO-POLICY-2026-09-15" in ids and "MACRO-CPI-2026-10-01" in ids


def test_faithful_trader_refuses_a_mizan_item_that_breaks_a_rule():
    m = mizan_items()
    future = to_trader_item(next(i for i in m if i.id == FUTURE_ANN))
    other = to_trader_item(next(i for i in m if i.ticker == "HBL"))
    from app.schemas import EvidenceBundle
    with pytest.raises(ValidationError, match="look-ahead"):
        EvidenceBundle(ticker="OGDC", as_of=AS_OF, items=(future,))
    with pytest.raises(ValidationError, match="ticker isolation"):
        EvidenceBundle(ticker="OGDC", as_of=AS_OF, items=(other,))


# --- the store from a Mizan snapshot ------------------------------------------------------

def test_the_store_holds_every_mizan_item_with_the_same_id(store):
    for m in mizan_items():
        got = store.index.get(m.id)
        assert got is not None and got.text == m.text and got.date == m.date
    assert store.snapshot_name == "mizan:bridge-test"


def test_indicators_and_base_rates_are_derived_from_mizan_prices_without_look_ahead(store):
    b = build_bundle(store, "OGDC", AS_OF)
    assert b.as_of == AS_OF and all(i.date <= AS_OF for i in b.items)
    assert FUTURE_ANN not in b.ids() and FUTURE_MACRO not in b.ids()
    assert {i.ticker for i in b.items} <= {"OGDC", MACRO}
    ind = [i for i in b.items if i.kind == "indicator" and not is_baserate(i)]
    base = [i for i in b.items if is_baserate(i)]
    assert len(ind) == 1 and ind[0].date == AS_OF and "rsi_14" in ind[0].values
    assert {int(i.values["horizon_days"]) for i in base} == {1, 2, 5}
    # the newest macro value of each series is in the bundle (MACRO isolation rule), the later policy rate is not
    assert "MACRO-POLICY-2026-09-15" in b.ids() and "MACRO-CPI-2026-10-01" in b.ids()


def test_a_derived_item_for_a_day_uses_closes_up_to_that_day_only(snap, tmp_path):
    # cutting the snapshot at AS_OF must give the same indicator item for AS_OF: nothing later was used to compute it
    cut = tmp_path / "cut"
    from mizan.data.snapshot import write_snapshot
    write_snapshot([i for i in mizan_items() if i.date <= AS_OF], cut / "cut")
    full = load_mizan_store(bsettings(tmp_path, snap))
    short = load_mizan_store(bsettings(tmp_path, cut))
    one = lambda s: next(i for i in build_bundle(s, "OGDC", AS_OF).items if i.kind == "indicator" and not is_baserate(i))   # noqa: E731
    assert one(full) == one(short)


def test_stable_ids_loading_twice_gives_the_same_items(snap, tmp_path):
    a = load_mizan_store(bsettings(tmp_path, snap))
    b = load_mizan_store(bsettings(tmp_path, snap))
    assert sorted(a.index.ids()) == sorted(b.index.ids())
    assert build_bundle(a, "OGDC", AS_OF) == build_bundle(b, "OGDC", AS_OF)


def test_a_tampered_or_missing_mizan_snapshot_is_refused_with_a_reason(snap, tmp_path):
    with pytest.raises(BridgeError, match="no usable Mizan snapshot"):
        mizan_snapshot_folder(bsettings(tmp_path, tmp_path / "empty"))
    with pytest.raises(BridgeError, match="missing"):
        mizan_snapshot_folder(bsettings(tmp_path, snap, mizan_snapshot_name="nope"))
    bad = tmp_path / "bad"
    folder = write_mizan_snapshot(bad, "tampered")
    with open(folder / "items.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"id": "X", "ticker": "OGDC", "source": "x", "type": "announcement", "date": "2026-01-02", "text": "added"}) + "\n")
    with pytest.raises(BridgeError, match="cannot be used"):
        load_mizan_store(bsettings(tmp_path, bad))


# --- Mizan's retrieval inside the debate ---------------------------------------------------

def test_mizan_normalised_bm25_ranks_a_paraphrase_that_plain_words_miss(store, tmp_path):
    assert question_tokenizer(bsettings(tmp_path, tmp_path)) is None
    tok = question_tokenizer(bsettings(tmp_path, tmp_path, debate_question_ranker="mizan_normalized"))
    b = build_bundle(store, "OGDC", AS_OF)
    q = "dividends paid out"                       # the results item says "dividend" (singular): only the stemmed words match it
    plain = select_context(b, 10000, q)
    norm = select_context(b, 10000, q, tokenizer=tok)
    score = lambda sel: next(s.relevance for s in sel.selected if s.item.id == "OGDC-RES-2026-09-25")   # noqa: E731
    assert not score(plain) and score(norm) > 0


def test_the_debate_context_uses_the_configured_ranker(store, tmp_path):
    q = "dividends paid out"
    plain = build_debate_context(store, "OGDC", AS_OF, 2, bsettings(tmp_path, tmp_path), q)
    norm = build_debate_context(store, "OGDC", AS_OF, 2, bsettings(tmp_path, tmp_path, debate_question_ranker="mizan_normalized"), q)
    assert plain.bundle == norm.bundle
    assert any(s.relevance for s in norm.selection.selected if s.item.id == "OGDC-RES-2026-09-25")
    assert not any(s.relevance for s in plain.selection.selected if s.item.id == "OGDC-RES-2026-09-25")


# --- a whole debate on a Mizan snapshot (scripted fake model) -------------------------------

def scripted(store, tmp_path):
    ctx = build_debate_context(store, "OGDC", AS_OF, 2, bsettings(tmp_path, tmp_path))
    return ctx, [bull_arg(ctx), bear_arg(ctx), judge_dec(ctx)]


def test_a_plain_debate_runs_on_a_mizan_snapshot_and_cites_mizan_ids(store, tmp_path):
    ctx, responses = scripted(store, tmp_path)
    run = run_debate("OGDC", AS_OF, 2, FakeLLM(responses), bsettings(tmp_path, tmp_path), store)
    assert run.status == "ok" and run.snapshot == "mizan:bridge-test" and run.prediction.direction == "up"
    assert set(run.prediction.cited_ids) <= store.index.ids() | set(ctx.ids)
    assert FUTURE_ANN not in run.context_ids and all(store.index.get(i) is None or store.index.get(i).date <= AS_OF for i in run.context_ids)


def test_the_faithfulness_layer_runs_at_l0_on_a_mizan_snapshot(store, tmp_path):
    _, responses = scripted(store, tmp_path)
    run = run_faithful_debate("OGDC", AS_OF, 2, FakeLLM(responses), bsettings(tmp_path, tmp_path), store, level="L0")
    rep = run.faithfulness
    assert rep is not None and rep.level == "L0"
    assert run.plain_prediction is not None and run.final_prediction is not None
    assert rep.composite is None or 0.0 <= rep.composite <= 1.0


def test_the_newest_date_is_the_last_mizan_price_day(store):
    assert store.latest_date() == date(2026, 10, 20)      # the future MACRO item is the newest item of the snapshot
    assert max(i.date for i in store.index.for_ticker("OGDC") if i.kind == "price") == LAST_PRICE


def test_empty_mizan_settings_keep_the_defaults(monkeypatch):
    from app.core.config import REPO_ROOT, Settings
    monkeypatch.setenv("MIZAN_ROOT", "")
    monkeypatch.setenv("MIZAN_SNAPSHOTS_DIR", "")
    s = Settings(_env_file=None)
    assert s.mizan_root == REPO_ROOT.parent and (s.mizan_root / "mizan" / "schemas.py").exists()
    assert s.mizan_snapshots_dir is None and s.evidence_source == "faithful" and s.debate_question_ranker == "plain"
