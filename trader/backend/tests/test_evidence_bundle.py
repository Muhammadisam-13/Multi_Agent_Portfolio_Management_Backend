# The look-ahead, isolation and "all eligible items" cases follow Multi_Agent_Portfolio_Management_Backend/tests/test_bundle.py and
# test_store_and_tickers.py (commit ac2b73f), adapted to the store-based build_bundle and our EvidenceItem; the rest is new.
"""As-of bundles: no look-ahead, ticker isolation, window, series, determinism."""

import random
from datetime import date, datetime

import pytest

from app.evidence.bundle import SECTOR_INDEX, build_bundle, price_context_item
from app.evidence.context import render_context
from app.evidence.index import DuplicateEvidenceId
from app.evidence.store import EvidenceStore
from app.schemas import MACRO, EvidenceBundle, EvidenceItem
from tests.evidence_helpers import LAST, make_store, quant_items, snapshot_items
from tests.test_signals_cards import DAYS, build_store


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_store(tmp_path_factory.mktemp("evidence"))


def kinds(bundle, kind):
    return [i for i in bundle.items if i.kind == kind]


def test_defaults_latest_indicator_price_context_window_and_market_context(store):
    b = build_bundle(store, "OGDC", LAST)
    ind = kinds(b, "indicator")
    assert [i.id for i in ind] == [f"OGDC-IND-{LAST}"]                                  # only the latest indicator summary
    ctx = [i for i in b.items if "-PXCTX-" in i.id]
    assert len(ctx) == 1 and ctx[0].values["trading_days"] == 20 and ctx[0].date == LAST
    assert ctx[0].values["first_close"] == store.index.get(f"OGDC-PRICE-{DAYS[DAYS.index(LAST) - 19]}").value
    assert not kinds(b, "price") or all("-PXCTX-" in i.id for i in kinds(b, "price"))     # daily price rows are not in the bundle
    ann = [i for i in b.items if i.kind == "announcement"]
    assert ann and all((LAST - i.date).days <= 30 for i in ann)                         # 28 board meetings in the year, only the window's here
    assert any(i.id == "OGDC-ANN-999" for i in ann)
    assert any(i.id.startswith("QS-PSX-OGDC-") for i in b.items) and any(i.id.startswith("QSUM-PSX-OGDC-") for i in b.items)


def test_market_context_kse100_sector_index_usdpkr_age_and_latest_old_series(store):
    b = build_bundle(store, "OGDC", LAST)
    macro = {i.id.split("-")[1]: i for i in kinds(b, "macro")}
    assert set(macro) == {"KSE100", "OGTI", "USDPKR", "BRENT"}                          # OGDC: its own sector index, not BKTI
    assert macro["BRENT"].date == date(2026, 8, 4) and (LAST - macro["BRENT"].date).days > 30   # older than the window but the latest of its series
    assert "age at that date" in macro["USDPKR"].text and macro["USDPKR"].values["age_days_at_item_date"] == 1.0
    assert {i.id.split("-")[1] for i in kinds(build_bundle(store, "HBL", LAST), "macro")} == {"KSE100", "BKTI", "USDPKR", "BRENT"}
    assert SECTOR_INDEX["Oil & Gas Exploration Companies"] == "OGTI" and SECTOR_INDEX["Commercial Banks"] == "BKTI"
    assert [i.id for i in kinds(b, "tone")] == ["MACRO-TONE-PAKECON-2026-11-09"]


def test_items_older_than_the_window_are_dropped_but_a_longer_window_keeps_them(store):
    n_ann = lambda w: len([i for i in build_bundle(store, "OGDC", LAST, window_days=w).items if i.kind == "announcement"])   # noqa: E731
    assert n_ann(10) == n_ann(30) == 1 < n_ann(60) < n_ann(400)                         # the notice of 2026-11-10; the board meetings end in late September
    assert n_ann(400) == len([i for i in store.index.for_ticker("OGDC") if i.kind == "announcement"])


def test_ticker_isolation_macro_is_the_only_exception(store):
    for t, other in (("OGDC", "HBL"), ("HBL", "OGDC")):
        b = build_bundle(store, t, LAST)
        assert {i.ticker for i in b.items} <= {t, MACRO}
        assert not any(other in i.id.split("-")[0:3] and i.ticker == other for i in b.items)
    assert any(i.ticker == MACRO for i in build_bundle(store, "OGDC", LAST).items)


def test_a_bundle_cannot_be_built_with_a_later_or_foreign_item():
    item = EvidenceItem(id="X-1", ticker="HBL", source="s", kind="announcement", date=date(2026, 11, 12), text="later")
    with pytest.raises(ValueError, match="look-ahead"):
        EvidenceBundle(ticker="HBL", as_of=LAST, items=(item,))
    with pytest.raises(ValueError, match="ticker isolation"):
        EvidenceBundle(ticker="OGDC", as_of=date(2026, 11, 13), items=(item,))


def test_item_dated_exactly_as_of_is_included_and_the_day_before_has_nothing_later(store):
    b = build_bundle(store, "OGDC", date(2026, 11, 10))
    assert "OGDC-ANN-999" in b.ids()                                                    # dated 2026-11-10
    assert "OGDC-ANN-999" not in build_bundle(store, "OGDC", date(2026, 11, 9)).ids()
    assert all(i.date <= date(2026, 11, 9) for i in build_bundle(store, "OGDC", date(2026, 11, 9)).items)


def test_as_of_before_all_data_gives_cards_only_or_nothing_and_never_crashes(store):
    b = build_bundle(store, "OGDC", date(2025, 6, 30))
    assert all(i.date <= date(2025, 6, 30) for i in b.items) and not kinds(b, "indicator") and not kinds(b, "macro")


def test_unknown_ticker_blank_ticker_and_datetime_as_of(store):
    assert build_bundle(store, "ZZZZ", LAST).ticker == "ZZZZ"                           # market-level items only
    assert {i.ticker for i in build_bundle(store, "zzzz", LAST).items} <= {MACRO}
    with pytest.raises(ValueError):
        build_bundle(store, "  ", LAST)
    with pytest.raises(TypeError):
        build_bundle(store, "OGDC", datetime(2026, 11, 11))                             # type: ignore[arg-type]


def test_duplicate_ids_are_an_error(tmp_path):
    items = snapshot_items()
    _, signals, _ = build_store(tmp_path)
    with pytest.raises(DuplicateEvidenceId):
        EvidenceStore(items + [items[0]], signals)
    card_id = next(iter(signals.card_ids.values()))
    clash = EvidenceItem(id=card_id, ticker="OGDC", source="s", kind="announcement", date=LAST, text="clash")
    with pytest.raises(DuplicateEvidenceId):
        EvidenceStore(items + [clash], signals)


def test_loading_and_building_are_deterministic(tmp_path, store):
    other = make_store(tmp_path / "again")
    assert other.fingerprint == store.fingerprint and [i.id for i in other.index] == [i.id for i in store.index]
    a, b = build_bundle(store, "OGDC", LAST), build_bundle(other, "OGDC", LAST)
    assert a == b and render_context(a.items) == render_context(b.items)
    assert [(i.date, i.id) for i in a.items] == sorted((i.date, i.id) for i in a.items)
    assert build_bundle(store, "OGDC", LAST) == build_bundle(store, "OGDC", LAST)


def test_price_context_item_numbers_come_from_the_price_items(store):
    item = price_context_item(store, "OGDC", LAST, 5)
    days = DAYS[DAYS.index(LAST) - 4:DAYS.index(LAST) + 1]
    closes = [store.index.get(f"OGDC-PRICE-{d}").value for d in days]
    assert item.id == f"OGDC-PXCTX-{LAST}-5D" and item.value == closes[-1] and item.values["high_close"] == max(closes)
    assert item.values["change_pct"] == pytest.approx((closes[-1] / closes[0] - 1) * 100, abs=1e-3)
    assert store.get(item.id) == item and store.get(item.id, date(2026, 11, 9)) is None     # rebuilt from its id, hidden before its date
    assert price_context_item(store, "OGDC", date(2025, 1, 1)) is None


# --- look-ahead, property style: the bundle for an as_of must not depend on anything later -------------------------------------------

def test_bundle_and_render_equal_those_of_a_store_cut_at_as_of_for_random_dates(tmp_path):
    """Derived items (cards, summary, price context) are built for as_of. A store that never saw anything later must give the same bundle."""
    full = make_store(tmp_path / "full")
    rng = random.Random(20261113)
    history = [d for d in DAYS if date(2026, 8, 3) <= d <= date(2026, 10, 20)] + [date(2026, 5, 4)]      # 20+ board meetings have happened from August on
    with_cards = 0
    for n, as_of in enumerate(sorted(rng.sample(history, 5))):
        cut = make_store(tmp_path / f"cut{n}", end=as_of)
        for ticker in ("OGDC", "HBL"):
            a, b = build_bundle(full, ticker, as_of), build_bundle(cut, ticker, as_of)
            assert all(i.date <= as_of for i in a.items), as_of
            assert {i.ticker for i in a.items} <= {ticker, MACRO}
            assert [i.model_dump() for i in a.items] == [i.model_dump() for i in b.items], (ticker, as_of)
            assert render_context(a.items) == render_context(b.items)
            with_cards += any(i.id.startswith("QS-") and i.values.get("n_cases_1d") for i in a.items)      # calibrated cards: the check is not vacuous
    assert with_cards >= 2


def test_every_id_in_a_bundle_resolves_to_the_same_item_through_the_store(store):
    as_of = date(2026, 10, 23)
    b = build_bundle(store, "OGDC", as_of)
    for item in b.items:
        assert store.exists(item.id)
        assert store.get(item.id, as_of) == item, item.id


def test_quant_items_fixture_is_self_consistent():
    ids = [i.id for i in quant_items()]
    assert len(ids) == len(set(ids))


def test_every_tone_series_contributes_only_its_latest_value(tmp_path):
    from tests.signals_helpers import tone

    _, signals, _ = build_store(tmp_path)
    sbp = [tone(date(2026, 10, 28), date(2026, 10, 27), -1.7).model_copy(update={"id": "MACRO-TONE-SBP-2026-10-27"}),
           tone(date(2026, 11, 2), date(2026, 11, 1), -1.9).model_copy(update={"id": "MACRO-TONE-SBP-2026-11-01"})]
    st = EvidenceStore(snapshot_items() + sbp, signals, "synthetic")
    assert sorted(i.id for i in kinds(build_bundle(st, "OGDC", LAST), "tone")) == ["MACRO-TONE-PAKECON-2026-11-09", "MACRO-TONE-SBP-2026-11-01"]
    assert [i.id for i in kinds(build_bundle(st, "OGDC", date(2026, 10, 30)), "tone")] == ["MACRO-TONE-SBP-2026-10-27"]


def test_the_daily_summary_names_only_cards_that_are_in_the_bundle(store):
    named = 0
    for as_of in (date(2026, 9, 25), date(2026, 10, 2), date(2026, 10, 23), date(2026, 11, 4), LAST):
        b = build_bundle(store, "OGDC", as_of)
        summary = next(i for i in b.items if i.id.startswith("QSUM-PSX-OGDC-"))
        top = [c for c in (summary.details or {}).get("top_card_ids", "").split(",") if c]
        assert all(card_id in b.ids() for card_id in top), (as_of, top)
        named += bool(top)
    assert named >= 3                                                                      # the check is not vacuous


def test_invariants_hold_for_dates_across_the_whole_history_on_the_full_store(store):
    """Date and isolation invariants for seeded random dates over the whole year and beyond (before the data, on weekends, after the end)."""
    rng = random.Random(99)
    span = (date(2026, 12, 31) - date(2025, 12, 1)).days
    for n in range(40):
        as_of = date(2025, 12, 1).fromordinal(date(2025, 12, 1).toordinal() + rng.randrange(span))
        for ticker in ("OGDC", "HBL"):
            b = build_bundle(store, ticker, as_of)
            assert all(i.date <= as_of for i in b.items), (ticker, as_of)
            assert {i.ticker for i in b.items} <= {ticker, MACRO} and len(b.ids()) == len(b.items)
            assert all(store.get(i.id, as_of) == i for i in b.items if i.id.startswith(("QSUM-", "OGDC-PX", "HBL-PX")))
