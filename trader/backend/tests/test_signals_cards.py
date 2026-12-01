"""Signal cards, the store, the daily summary, the IC computation and the API (all offline, hand-made data)."""

from datetime import date

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.data.quant.limits import PriceLimitSchedule
from app.data.qual.scoring.pipeline import score_evidence
from app.data.tickers import load_universe
from app.main import create_app
from app.schemas import MACRO, EvidenceBundle
from app.signals.cards import CardIds, attention, card_to_item
from app.signals.event_study import event_returns
from app.signals.store import SignalStore, SignalStoreError, write_store
from app.signals.usefulness import event_level, spearman
import pandas as pd

from tests.signals_helpers import ann, bdays, calendar, filing, make_settings, news, tone

DAYS = bdays("2026-01-01", "2026-12-31")
CAL = calendar()


def _items():
    out = []
    for k, d in enumerate(DAYS[5:200:7]):                              # 28 board meetings for OGDC: enough for a calibration
        out.append(ann("OGDC", d, "Board Meeting", f"{100 + k}"))
    out += [filing("HBL", date(2026, 8, 4), date(2026, 6, 30), "HYR", 20.0, cash_pct=60, stage="interim ii"),
            filing("HBL", date(2026, 10, 23), date(2026, 9, 30), "IIIQ", 33.0, cash_pct=60, stage="interim iii"),
            news(MACRO, date(2026, 11, 10), "SBP cuts policy rate as inflation eases", "m1"),
            ann("OGDC", date(2026, 11, 10), "Board Meeting", "999", hh=16)]
    return out


def build_store(tmp_path, extra=(), name="s1", end=date(2026, 11, 11)):
    st = make_settings(tmp_path)
    px = pd.Series([100.0 + (i % 5) for i in range(len(DAYS))], index=DAYS)
    closes = {"OGDC": px, "HBL": px * 2}
    index = pd.Series([1000.0 + (i % 3) for i in range(len(DAYS))], index=DAYS)
    items = [i for i in _items() + list(extra) if i.date <= end]
    run = score_evidence(items, st, CAL, load_universe(), closes, build_end=end)
    ids = CardIds(tmp_path / "card_ids.json")
    ids.assign(run.events)
    ids.save()
    rows = event_returns(run.events, closes, index, CAL, PriceLimitSchedule.constant(10.0), 1.0)
    tones = [tone(date(2026, 11, 10), date(2026, 11, 9), -1.25)]
    folder = write_store(tmp_path / "signals" / name, run.events, rows, tones, CAL.days, ids.map,
                         {"created_utc": f"2026-11-12T00:00:0{len(name)}", "tickers": ["OGDC", "HBL"],
                          "settings": {"signals_min_cases": 20, "signals_bootstrap_draws": 300, "qual_half_life_days": st.qual_half_life_days}})
    return st, SignalStore.load(folder), run


def test_card_has_every_field_and_a_stable_id(tmp_path):
    _, store, _ = build_store(tmp_path)
    cards = store.cards("HBL", date(2026, 11, 11), limit=50)
    res = next(c for c in cards if c.event_type == "results")
    div = next(c for c in cards if c.event_type == "dividend_or_bonus")
    assert res.id.startswith("QS-PSX-HBL-20261023-") and res.outcome == "beat" and res.scores["rules"] == 1.0
    assert div.outcome == "same" and div.quote is None and div.calibration_as_of == date(2026, 11, 11)
    assert res.expected_move_pct is None and res.calibration_status == "not enough history"     # one results event only
    assert res.sources[0].name == "psx_results" and 0 < res.decay < 1 and res.weight == pytest.approx(res.relevance * res.credibility * res.decay, abs=1e-3)
    again = CardIds(tmp_path / "card_ids.json")
    later = filing("HBL", date(2026, 10, 23), date(2026, 9, 30), "IIIQ", 31.0, basis="consolidated", hh=17)
    run2 = score_evidence(_items() + [later], make_settings(tmp_path), CAL, load_universe(), build_end=date(2026, 11, 11))
    m = again.assign(run2.events)
    key = next(k for k, v in store.card_ids.items() if v == res.id)
    assert m[key] == res.id and len(m) == len(store.card_ids) + 1                              # old ids kept, one new id


def test_calibrated_board_meetings_give_an_expected_move_and_the_item_fits_a_bundle(tmp_path):
    _, store, _ = build_store(tmp_path)
    as_of = date(2026, 11, 11)
    card = store.cards("OGDC", as_of, limit=1)[0]
    assert card.event_type == "board_meeting_notice" and card.expected_move_pct and card.n_cases >= 20
    assert set(card.expected_move_pct) == {"1d", "2d", "5d"}
    item = card_to_item(card)
    assert item.kind == "qual_score" and item.value == card.expected_move_pct["1d"].mean_pct and item.values["n_cases_1d"] >= 20
    EvidenceBundle(ticker="OGDC", as_of=as_of, items=(item,))
    with pytest.raises(ValueError):
        EvidenceBundle(ticker="OGDC", as_of=date(2026, 11, 9), items=(item,))


def test_cards_read_for_a_past_date_do_not_change_when_later_events_are_added(tmp_path):
    """Read-time look-ahead guard: stored cards carry no expected move; it comes from calibration(as_of)."""
    past = date(2026, 9, 30)
    _, a, _ = build_store(tmp_path / "a", end=date(2026, 9, 30))
    more = [ann("OGDC", d, "Board Meeting", f"{500 + k}") for k, d in enumerate(DAYS[200:240:4])]
    _, b, _ = build_store(tmp_path / "b", extra=more)
    ca = [c.model_dump(exclude={"id"}) for c in a.cards("OGDC", past, limit=500)]
    cb = [c.model_dump(exclude={"id"}) for c in b.cards("OGDC", past, limit=500)]
    assert ca == cb and a.calibration(past).model_dump() == b.calibration(past).model_dump()


def test_sources_and_cards_after_as_of_are_hidden_and_building_one_is_refused(tmp_path):
    _, store, _ = build_store(tmp_path)
    assert all(c.date <= date(2026, 10, 1) for c in store.cards("OGDC", date(2026, 10, 1), limit=500))
    from app.signals.cards import build_card
    e = next(e for e in store.events if e.date == date(2026, 11, 10))
    with pytest.raises(ValueError, match="look-ahead"):
        build_card(e, "x", date(2026, 11, 9), store.calibration(date(2026, 11, 9)), {})


def test_summary_score_attention_tone_and_top_cards(tmp_path):
    _, store, _ = build_store(tmp_path)
    s = store.summary("HBL", date(2026, 10, 23))
    assert s.cards_used == 4 and s.qual_score > 0 and len(s.top_cards) == 4 and s.market_cards == 0      # 2 filings x (results, payout)
    t = store.summary("OGDC", date(2026, 11, 11))
    assert t.gdelt_tone_pakistan["tone"] == -1.25 and t.gdelt_tone_pakistan["date"] == "2026-11-10"
    assert store.summary("OGDC", date(2026, 11, 9)).gdelt_tone_pakistan is None
    assert t.market_cards == 1                                                      # the MACRO headline, reported apart


def test_attention_z_score_and_its_guards():
    days = DAYS[:61]
    counts = {d: (1 if k % 2 else 0) for k, d in enumerate(days[:-1])} | {days[-1]: 5}
    n, z, note = attention(counts, days, days[-1])
    assert n == 5 and z > 2 and "previous 60" in note
    assert attention({}, days[:10], days[9])[1] is None
    assert attention({d: 1 for d in days}, days, days[-1])[1] is None


def test_store_refuses_a_tampered_file(tmp_path):
    _, store, _ = build_store(tmp_path)
    (store.folder / "events.jsonl").write_text("{}\n", encoding="utf-8")
    with pytest.raises(SignalStoreError, match="hash"):
        SignalStore.load(store.folder)


def test_spearman_and_event_level_ic():
    assert spearman(np.array([1, 2, 3, 4.0]), np.array([10, 20, 30, 45.0])) == pytest.approx(1.0)
    assert spearman(np.array([1, 2, 3, 4.0]), np.array([4, 3, 2, 1.0])) == pytest.approx(-1.0)
    assert spearman(np.array([1, 1, 1.0]), np.array([1, 2, 3.0])) is None


def test_event_level_ic_reports_a_constant_signal(tmp_path):
    _, store, run = build_store(tmp_path)
    res = {(r.name, r.horizon): r for r in event_level(run.events, store.returns)}
    bm = res[("board_meeting_notice", 1)]
    assert bm.ic is None and "distinct" in bm.note and bm.n >= 20


# --- API --------------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def api(tmp_path):
    st, store, _ = build_store(tmp_path / "data" / "cache")
    st = st.model_copy(update={"data_dir": tmp_path / "data"})
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    return TestClient(app)


def test_api_signals_summary_and_calibration(api):
    body = api.get("/tickers/HBL/signals", params={"as_of": "2026-11-11"}).json()
    assert body["count"] == 4 and body["calibration_as_of"] == "2026-11-11" and "This is AI" in body["warning"]
    assert api.get("/tickers/OGDC/signals", params={"as_of": "2026-11-11", "include_market": True, "limit": 50}).json()["count"] >= 2
    s = api.get("/tickers/HBL/signal-summary", params={"as_of": "2026-10-23"}).json()
    assert s["summary"]["cards_used"] == 4
    c = api.get("/signals/calibration", params={"as_of": "2026-11-11"}).json()
    assert c["calibration"]["entries"]["board_meeting_notice"]["status"] == "ok"
    assert c["calibration"]["entries"]["results"]["status"] == "not enough history"


def test_api_errors(api, tmp_path):
    assert api.get("/tickers/NOPE/signals").status_code == 404
    assert api.get("/tickers/HBL/signals", params={"as_of": "2026-13-01"}).status_code == 422
    assert api.get("/tickers/HBL/signals", params={"limit": 0}).status_code == 422
    assert api.get("/tickers/LUCK/signals").status_code == 503                      # in the universe, not in the store
    st = make_settings(tmp_path / "empty")
    app = create_app(st)
    app.dependency_overrides[get_settings] = lambda: st
    r = TestClient(app).get("/signals/calibration")
    assert r.status_code == 503 and "app.signals.build" in r.json()["detail"]


def test_api_never_fetches_or_calls_a_model(api, monkeypatch):
    import app.llm as llm_pkg
    import app.data.fetch.client as client_mod
    monkeypatch.setattr(llm_pkg, "get_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM called")))
    monkeypatch.setattr(client_mod.PoliteClient, "get_text", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetch")))
    assert api.get("/tickers/OGDC/signal-summary").status_code == 200
    assert api.get("/tickers/OGDC/signals").status_code == 200


def test_quotes_come_only_from_source_wording(tmp_path):
    """The results-table title is written by us (4a), so a results card has no quote; a PSX announcement title is PSX's own wording."""
    _, store, _ = build_store(tmp_path)
    assert all(c.quote is None for c in store.cards("HBL", date(2026, 11, 11), limit=50))
    assert store.cards("OGDC", date(2026, 11, 11), limit=1)[0].quote == "Board Meeting"
