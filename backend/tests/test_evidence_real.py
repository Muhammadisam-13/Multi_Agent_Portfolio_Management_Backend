"""A few checks on the real frozen snapshot and signal store (git-ignored data: skipped when it is not on this machine)."""

from datetime import date
from pathlib import Path

import pytest

from app.core.config import Settings
from app.evidence.bundle import build_bundle
from app.evidence.context import line_cost, render_context, select_context
from app.evidence.store import EvidenceStore
from app.schemas import MACRO

DATA = Path(__file__).resolve().parents[2] / "data"
SNAP = DATA / "snapshots" / "qual-5tickers-2026-11"
HAVE = (SNAP / "items.jsonl").exists() and any((DATA / "cache" / "signals").glob("*/manifest.json"))
pytestmark = pytest.mark.skipif(not HAVE, reason="the real snapshot and signal store are git-ignored and not on this machine")


@pytest.fixture(scope="module")
def store():
    return EvidenceStore.load(Settings(_env_file=None, snapshot_name=SNAP.name))


def test_loading_is_deterministic(store):
    again = EvidenceStore.load(Settings(_env_file=None, snapshot_name=SNAP.name))
    assert again.fingerprint == store.fingerprint and [i.id for i in again.index] == [i.id for i in store.index]


@pytest.mark.parametrize("as_of", [date(2026, 10, 30), date(2026, 10, 20)])
def test_real_bundle_has_no_later_items_no_other_tickers_and_resolves_every_id(store, as_of):
    b = build_bundle(store, "OGDC", as_of)
    assert len(b.items) >= 8 and all(i.date <= as_of for i in b.items) and {i.ticker for i in b.items} <= {"OGDC", MACRO}
    assert any(i.kind == "indicator" for i in b.items) and any(i.id.startswith("QS-PSX-OGDC-") for i in b.items)
    for item in b.items:
        assert store.get(item.id, as_of) == item
    assert b == build_bundle(store, "OGDC", as_of) and render_context(b.items) == render_context(build_bundle(store, "OGDC", as_of).items)


def test_real_budget_is_respected_and_the_drop_report_adds_up(store):
    b = build_bundle(store, "OGDC", date(2026, 10, 30))
    for budget in (200, 800, 1500, 3500):
        sel = select_context(b, budget)
        assert sel.used_tokens <= budget == sel.budget_tokens
        assert sel.used_tokens == sum(line_cost(s.line) for s in sel.selected) and len(sel.selected) + len(sel.dropped) == len(b.items)
    assert select_context(b, 3500).selected[0].item.kind == "indicator"


def test_before_the_snapshot_starts_only_signal_cards_exist(store):
    b = build_bundle(store, "OGDC", date(2025, 6, 30))
    assert b.items and all(i.date <= date(2025, 6, 30) for i in b.items)
    assert {i.kind for i in b.items} == {"qual_score"}


SNAP12 = DATA / "snapshots" / "psx-12m-2026-11"


@pytest.mark.skipif(not (SNAP12 / "items.jsonl").exists(), reason="the 12-month snapshot is not on this machine")
def test_the_12_month_snapshot_gives_usdpkr_and_the_global_series_with_their_age_at_as_of():
    """`qual-5tickers-2026-11` (the default snapshot) has only the three indices; the series are in the 12-month snapshot."""
    st = EvidenceStore.load(Settings(_env_file=None, snapshot_name=SNAP12.name))
    as_of = date(2026, 10, 30)
    b = build_bundle(st, "OGDC", as_of)
    series = {i.id.split("-")[1] for i in b.items if i.kind == "macro"}
    assert {"KSE100", "OGTI", "USDPKR", "BRENT", "US10Y", "USD_BROAD"} <= series and "BKTI" not in series
    lines = {s.item.id.split("-")[1]: s.line for s in select_context(b, 100000).selected if s.item.kind == "macro"}
    usd = next(i for i in b.items if i.id.startswith("MACRO-USDPKR-"))
    age = (as_of - date.fromisoformat(usd.id.split("-", 2)[2])).days
    assert "visible from" in usd.text and (age == 0 or f"[age at as_of {as_of}: {age} days]" in lines["USDPKR"])
    assert all(i.date <= as_of for i in b.items)
