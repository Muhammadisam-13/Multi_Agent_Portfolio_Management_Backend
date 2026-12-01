"""Final review (2026-11-14), part 1: mutation tests for look-ahead and ticker isolation on paths the earlier tests did not cover.

A de-duplicated event lists LATER repeats of itself in `sources` (and counts them in `details`), and a PSX tag such as REVOKED was seen when the page was fetched.
Found on the real snapshot (24 items with a report dated after the item); fixed by `EvidenceItem.visible_on(as_of)`, which the bundle, the store lookup and the
qualitative endpoints apply; `EvidenceBundle` now refuses an item that still lists a later report. Also: the testkit checker, the indicator lookup and the
paper-portfolio column migration on an older database.
"""

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, create_engine, select

from app.core.config import Settings
from app.db import make_engine
from app.portfolio.tables import PaperPortfolioRow
from app.schemas import EvidenceBundle, EvidenceItem, SourceRef
from testkit.check import check_claim, make_context
from testkit.tests.kit_helpers import claim, question
from tests.evidence_helpers import make_store

D0, D1, D2 = date(2026, 9, 7), date(2026, 9, 8), date(2026, 9, 9)


def merged_item(**over) -> EvidenceItem:
    """A PSX notice posted on D0 and re-posted on D1 and D2 (what dedupe makes of three postings), with a tag seen at fetch time."""
    kw = dict(id="OGDC-ANN-1", ticker="OGDC", source="psx_announcements", kind="announcement", date=D0, text="OGDC announcement on 2026-09-07: Board Meeting.",
              sources=(SourceRef(source="psx_announcements", url="u1", date=D0), SourceRef(source="psx_announcements", url="u2", date=D1),
                       SourceRef(source="psx_announcements", url="u3", date=D2)),
              details={"title": "Board Meeting", "reports": 3, "merged_ids": "OGDC-ANN-2,OGDC-ANN-3", "fetched_utc": "2026-11-12T08:21:32+00:00",
                       "psx_tags_seen_at_fetch_not_at_posting": "REVOKED"})
    kw.update(over)
    return EvidenceItem(**kw)


# --- 1. look-ahead inside an item -----------------------------------------------------------------------------------------------------

def test_a_bundle_refuses_an_item_that_lists_a_later_report():
    with pytest.raises(ValueError, match="lists a report dated 2026-09-09"):
        EvidenceBundle(ticker="OGDC", as_of=D1, items=(merged_item(),))


@pytest.mark.parametrize("as_of, reports, merged", [(D0, 1, None), (D1, 2, "OGDC-ANN-2"), (D2, 3, "OGDC-ANN-2,OGDC-ANN-3")])
def test_visible_on_keeps_only_the_reports_known_on_as_of(as_of, reports, merged):
    seen = merged_item().visible_on(as_of)
    assert [s.date for s in seen.sources] == [d for d in (D0, D1, D2) if d <= as_of]
    assert seen.details["reports"] == reports and seen.details.get("merged_ids") == merged
    assert "psx_tags_seen_at_fetch_not_at_posting" not in seen.details                  # fetched 2026-11-12, after every as_of here
    EvidenceBundle(ticker="OGDC", as_of=as_of, items=(seen,))                            # now accepted


def test_visible_on_keeps_the_tag_from_the_fetch_day_and_returns_the_same_item_when_nothing_is_later():
    late = merged_item().visible_on(date(2026, 11, 12))
    assert late.details["psx_tags_seen_at_fetch_not_at_posting"] == "REVOKED" and late.details["reports"] == 3
    plain = merged_item(sources=None, details={"title": "Board Meeting"})
    assert plain.visible_on(D0) is plain


def test_bundle_store_lookup_and_qual_listing_never_show_a_later_report(tmp_path):
    from app.evidence.bundle import build_bundle

    store = make_store(tmp_path, extra=[merged_item()])
    for as_of in (D0, D1):
        b = build_bundle(store, "OGDC", as_of)
        item = next(i for i in b.items if i.id == "OGDC-ANN-1")
        assert all(s.date <= as_of for s in item.sources) and "REVOKED" not in str(item.details)
        got = store.get("OGDC-ANN-1", as_of)
        assert all(s.date <= as_of for s in got.sources) and got.details["reports"] == len(got.sources)
    assert store.get("OGDC-ANN-1", date(2026, 9, 6)) is None                             # dated after as_of: not found
    assert len(store.get("OGDC-ANN-1").sources) == 3                                    # no as_of: the frozen item as stored


def test_the_announcements_endpoint_applies_as_of_inside_the_item(tmp_path):
    from app.evidence.reader import SnapshotReader

    reader = SnapshotReader.__new__(SnapshotReader)
    reader.items = [merged_item()]
    rows = reader.qual_items(("announcement",), D1, "OGDC")
    assert [s.date for s in rows[0].sources] == [D0, D1] and rows[0].details["reports"] == 2


# --- 4. ticker isolation and look-ahead on other paths ---------------------------------------------------------------------------------

def test_the_testkit_checker_never_counts_another_tickers_item_as_found(tmp_path):
    store = make_store(tmp_path)
    ctx = make_context(store, question(ticker="OGDC", as_of=date(2026, 10, 30)))
    r = check_claim(claim("HBL looks firm.", "HBL-IND-2026-10-30"), ctx)
    assert r.other_ticker_ids == ["HBL-IND-2026-10-30"] and not r.resolved_ids and r.status != "verified" and not r.found_by_id
    hbl_close = next(i for i in store.index.for_ticker("HBL", date(2026, 10, 30)) if i.kind == "price" and i.date == date(2026, 10, 30)).value
    ogdc_close = next(i for i in store.index.for_ticker("OGDC", date(2026, 10, 30)) if i.kind == "price" and i.date == date(2026, 10, 30)).value
    assert hbl_close != ogdc_close
    r = check_claim(claim(f"OGDC closed at {hbl_close:.2f} PKR on 2026-10-30.", "", date(2026, 10, 30)), ctx)
    assert not r.found_by_number and r.status != "verified"                             # HBL's close is not OGDC's evidence


def test_the_testkit_checker_flags_a_cited_later_id_and_a_later_fact_date(tmp_path):
    store = make_store(tmp_path)
    ctx = make_context(store, question(ticker="OGDC", as_of=date(2026, 10, 30)))
    assert check_claim(claim("x", "OGDC-PRICE-2026-11-05"), ctx).lookahead_ids == ["OGDC-PRICE-2026-11-05"]
    r = check_claim(claim("OGDC closed higher.", "", date(2026, 11, 5)), ctx)
    assert r.lookahead_date and r.status == "lookahead"


def test_the_indicator_lookup_never_returns_a_base_rate_or_a_later_item():
    from app.evidence.reader import SnapshotReader

    d = date(2026, 10, 30)
    ind = EvidenceItem(id=f"OGDC-IND-{d}", ticker="OGDC", source="s", kind="indicator", date=d, text="t")
    base = EvidenceItem(id=f"OGDC-BASERATE-{d + timedelta(days=0)}-H2", ticker="OGDC", source="s", kind="indicator", date=d, text="b")
    later = EvidenceItem(id=f"OGDC-IND-{d + timedelta(days=4)}", ticker="OGDC", source="s", kind="indicator", date=d + timedelta(days=4), text="t")
    other = EvidenceItem(id=f"HBL-IND-{d}", ticker="HBL", source="s", kind="indicator", date=d, text="t")
    reader = SnapshotReader.__new__(SnapshotReader)
    reader.items = [later, base, other, ind]
    assert reader.indicator_item("OGDC", d).id == ind.id


def test_an_older_database_gains_the_paper_column_and_its_row_reads_back(tmp_path):
    url = f"sqlite:///{(tmp_path / 'old.db').as_posix()}"
    old = create_engine(url)
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE paper_portfolios (id INTEGER NOT NULL PRIMARY KEY, created_at DATETIME NOT NULL, start_date DATE NOT NULL, "
                          "start_cash_pkr FLOAT NOT NULL, cash_pkr FLOAT NOT NULL)"))
        conn.execute(text("INSERT INTO paper_portfolios (id, created_at, start_date, start_cash_pkr, cash_pkr) VALUES (1, '2026-11-14 10:00:00', '2026-10-30', 1000000, 990000)"))
    engine = make_engine(Settings(_env_file=None, database_url=url))
    with Session(engine) as s:
        row = s.exec(select(PaperPortfolioRow)).one()
    assert (row.start_cash_pkr, row.cash_pkr, row.profile_sale_net_pkr, row.start_date) == (1000000.0, 990000.0, None, date(2026, 10, 30))
    assert row.created_at.replace(tzinfo=timezone.utc) >= datetime(2026, 11, 14, tzinfo=timezone.utc)
