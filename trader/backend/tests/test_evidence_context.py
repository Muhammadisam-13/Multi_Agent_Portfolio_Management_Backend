# Budget, drop and determinism cases follow Multi_Agent_Portfolio_Management_Backend/tests/test_context.py and test_bm25.py (commit ac2b73f),
# adapted to our EvidenceItem, rendered-line costs and the new priority order; the rest is new.
"""Context selection (priority, budget, BM25 relevance) and rendering."""

import math
import re
from datetime import date, timedelta

import pytest

from app.evidence import search
from app.evidence.bundle import build_bundle
from app.evidence.claims import extract_numbers, numeric_fields_of
from app.evidence.context import GROUP_NAMES, group_of, line_cost, render_context, render_line, select_context
from app.schemas import MACRO, EvidenceBundle, EvidenceItem
from tests.evidence_helpers import LAST, make_store

AS_OF = date(2026, 10, 30)
LINE = re.compile(r"^\[(?P<id>[^\]]+)\] (?P<date>\d{4}-\d{2}-\d{2}) \| (?P<kind>[a-z_]+) \| (?P<source>[^|]+) \| (?P<text>.+)$")


def item(id, kind="announcement", day=AS_OF, text="x", ticker="OGDC", **kw):
    return EvidenceItem(id=id, ticker=ticker, source=kw.pop("source", "psx_announcements"), kind=kind, date=day, text=text, **kw)


def card(id, reliability, weight, day=AS_OF, text="card text"):
    return item(id, "qual_score", day, f"{text} reliability {reliability}", source="faithfultrader_scoring", values={"weight": weight},
                details={"reliability": reliability})


def make_bundle():
    return EvidenceBundle(ticker="OGDC", as_of=AS_OF, items=(
        item("OGDC-IND-2026-10-30", "indicator", text="OGDC indicators: close 306.78 PKR; RSI(14) 50.1.", values={"rsi_14": 50.1}),
        item("OGDC-PXCTX-2026-10-30-20D", "price", text="price context over 14 days", values={"change_pct": 2.6}),
        item("MACRO-KSE100-2026-10-30", "macro", text="KSE-100 close 166,409.25 points.", ticker=MACRO, source="psx_dps"),
        item("MACRO-OGTI-2026-10-30", "macro", text="OGTI close 33,648.58 points.", ticker=MACRO, source="psx_dps"),
        item("MACRO-USDPKR-2026-10-29", "macro", text="USD/PKR 280.1.", ticker=MACRO, source="frankfurter_sbp"),
        item("QSUM-PSX-OGDC-20261030", "qual_score", text="summary score +0.34", source="faithfultrader_scoring", values={"qual_score": 0.34}),
        card("QS-PSX-OGDC-20261029-1", "supported", 0.4, AS_OF - timedelta(days=1)),
        card("QS-PSX-OGDC-20261028-1", "supported", 0.9, AS_OF - timedelta(days=2)),
        card("QS-PSX-OGDC-20261030-2", "weak", 0.95),
        card("QS-PSX-OGDC-20261030-3", "no_history", 0.2),
        item("OGDC-ANN-1", day=AS_OF, text="OGDC announcement: board meeting notice", credibility=0.9),
        item("OGDC-ANN-2", day=AS_OF - timedelta(days=3), text="OGDC announcement: cash dividend declared", credibility=0.9),
        item("OGDC-ANN-3", day=AS_OF - timedelta(days=9), text="OGDC announcement: change of director", credibility=0.9),
    ))


def order(sel):
    return [s.item.id for s in sel.selected]


def test_priority_order_without_a_question():
    sel = select_context(make_bundle(), 100000)
    assert order(sel) == [
        "OGDC-IND-2026-10-30", "OGDC-PXCTX-2026-10-30-20D", "MACRO-KSE100-2026-10-30", "MACRO-OGTI-2026-10-30", "MACRO-USDPKR-2026-10-29",
        "QSUM-PSX-OGDC-20261030",
        "QS-PSX-OGDC-20261028-1", "QS-PSX-OGDC-20261029-1",                              # supported cards, by weight
        "QS-PSX-OGDC-20261030-2", "OGDC-ANN-1", "OGDC-ANN-2", "OGDC-ANN-3", "QS-PSX-OGDC-20261030-3"]    # the rest: weight, then newest
    assert [s.group for s in sel.selected] == [0, 1, 2, 2, 2, 3, 4, 4, 5, 5, 5, 5, 5] and not sel.dropped
    assert {GROUP_NAMES[g] for g in range(6)} >= {"indicator summary", "supported cards"}


def test_a_tight_budget_keeps_the_highest_priorities_and_reports_what_it_dropped():
    full = select_context(make_bundle(), 100000)
    for n in (1, 3, 6, 8, 11):
        budget = sum(s.tokens for s in full.selected[:n])
        sel = select_context(make_bundle(), budget)
        assert order(sel) == order(full)[:n] and sel.used_tokens == budget
        assert [d.id for d in sel.dropped] == order(full)[n:] and all("over budget" in d.reason for d in sel.dropped)
    one = select_context(make_bundle(), sum(s.tokens for s in full.selected[:2]))
    assert one.dropped_by_kind() == {"announcement": 3, "macro": 3, "qual_score": 5}


def test_budget_is_never_exceeded_and_used_tokens_is_the_sum_of_rendered_line_costs():
    for budget in (0, 1, 50, 120, 400, 900, 3500, 100000):
        for cpt in (3.0, 4.0):
            sel = select_context(make_bundle(), budget, None, cpt)
            assert sel.used_tokens <= budget
            assert sel.used_tokens == sum(line_cost(render_line(i, AS_OF), cpt) for i in sel.items) == sum(s.tokens for s in sel.selected)
            assert len(sel.selected) + len(sel.dropped) == len(make_bundle().items)
    assert select_context(make_bundle(), 0).selected == ()
    with pytest.raises(ValueError):
        select_context(make_bundle(), -1)


def test_line_cost_counts_characters_over_chars_per_token_plus_the_newline():
    assert line_cost("a" * 30, 3.0) == 11 and line_cost("a" * 31, 3.0) == 12 and line_cost("a" * 30, 4.0) == 9


def test_bm25_question_pulls_matching_items_up_inside_the_last_group_only():
    plain = order(select_context(make_bundle(), 100000))
    asked = select_context(make_bundle(), 100000, "cash dividend declared")
    assert order(asked)[:8] == plain[:8]                                                 # the groups above are not reordered by the question
    rest = order(asked)[8:]
    assert rest[0] == "OGDC-ANN-2" and plain[8:].index("OGDC-ANN-2") > 0                 # older and lower weight, but it is what was asked about
    by_id = {s.item.id: s for s in asked.selected}
    assert by_id["OGDC-ANN-2"].relevance and by_id["OGDC-ANN-2"].relevance > 0 and by_id["OGDC-ANN-1"].relevance is None
    assert select_context(make_bundle(), 100000, "cryptocurrency").items == select_context(make_bundle(), 100000).items    # nothing matches: same order
    assert select_context(make_bundle(), 100000, "  ").items == select_context(make_bundle(), 100000).items


def test_the_question_decides_what_survives_a_tight_budget():
    full = select_context(make_bundle(), 100000)
    room = max(s.tokens for s in full.selected[8:])                                      # room for any one of the last group, never for two
    keep = sum(s.tokens for s in full.selected[:8]) + room
    asked, plain = select_context(make_bundle(), keep, "director"), select_context(make_bundle(), keep)
    assert order(asked)[:8] == order(plain)[:8] == order(full)[:8]
    assert order(asked)[8:] == ["OGDC-ANN-3"] and "OGDC-ANN-3" not in order(plain)


def test_selection_is_deterministic_for_equal_scores_and_input_order():
    b = make_bundle()
    rev = EvidenceBundle(ticker=b.ticker, as_of=b.as_of, items=tuple(reversed(b.items)))
    for q in (None, "board meeting", "dividend"):
        assert order(select_context(b, 700, q)) == order(select_context(rev, 700, q)) == order(select_context(b, 700, q))


def test_bm25_search_helper():
    items = list(make_bundle().items)
    hits = search.search(items, "change of director", k=3)
    assert hits[0][0].id == "OGDC-ANN-3" and hits[0][1] > 0
    assert search.search(items, "") == [] and search.search([], "x") == [] and search.search(items, "the of and") == []
    assert search.tokenize("The Board approved a DIVIDEND of 3.00") == ["board", "approved", "dividend", "3", "00"]
    assert all(it.date <= AS_OF for it, _ in search.search(items, "close points", k=50))


# --- render ------------------------------------------------------------------------------------------------------------------------

def test_every_line_is_id_date_kind_source_text_on_one_line_and_cards_carry_their_label():
    sel = select_context(make_bundle(), 100000)
    for line in render_context(sel.items, AS_OF).split("\n"):
        assert LINE.match(line)
    assert sel.text == render_context(sel.items, AS_OF)
    lines = {s.item.id: s.line for s in sel.selected}
    assert "reliability supported" in lines["QS-PSX-OGDC-20261028-1"] and "reliability weak" in lines["QS-PSX-OGDC-20261030-2"]
    bare = item("QS-PSX-OGDC-20261029-9", "qual_score", text="no label in the text", source="faithfultrader_scoring", details={"reliability": "weak"})
    assert render_line(bare).endswith("[reliability: weak]")
    multi = item("OGDC-ANN-9", text="two\nlines   of\ttext")
    assert "\n" not in render_line(multi) and "two lines of text" in render_line(multi)


def test_named_numbers_are_spelled_out_unless_the_text_already_has_them():
    pc = render_line(make_bundle().items[1])
    assert "| fields: change_pct=2.6" in pc
    assert "fields:" not in render_line(make_bundle().items[0])                          # indicators: the text spells them
    big = item("OGDC-X", values={"median_value_20": 439274655.8})
    assert "median_value_20=439274656" in render_line(big)


def test_dawn_items_show_their_attribution_even_when_frozen_without_it():
    dawn = item("MACRO-NEWS-aa", "news", text="News (Dawn business RSS, 2026-10-30): SBP holds rate", ticker=MACRO, source="dawn_business")
    assert render_line(dawn).endswith("[Source: Dawn]")
    done = dawn.model_copy(update={"text": dawn.text + " [Source: Dawn]"})
    assert render_line(done).count("Source: Dawn") == 1
    assert "Source: Dawn" not in render_line(item("OGDC-ANN-8"))
    merged = item("OGDC-NEWS-bb", "news", text="x", source="psx_announcements",
                  sources=({"source": "dawn_business", "title": "t"},))                   # a merged event with a Dawn report among its sources
    assert "[Source: Dawn]" in render_line(merged)


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return make_store(tmp_path_factory.mktemp("ctx"))


def test_every_number_on_a_rendered_line_is_one_of_the_item_s_numbers(store):
    """Nothing is shown to the model that is not in the item's `value`, `values` or text (the grounding check will compare against exactly these)."""
    bundle = build_bundle(store, "OGDC", LAST)
    sel = select_context(bundle, 100000)
    assert len(sel.selected) > 10
    for s in sel.selected:
        known = list(numeric_fields_of(s.item).values()) + [n.value for n in extract_numbers(s.item.text)]
        body = LINE.match(s.line).group("text")
        for n in extract_numbers(body):
            if n.duration:                                                              # "[age at as_of ...: 100 days]" is a window, not a value
                continue
            assert any(math.isclose(abs(n.value), abs(k), rel_tol=0.01, abs_tol=1e-6) for k in known) or n.value in (1.0,), (s.item.id, n.raw)


def test_group_of_covers_every_kind_in_a_real_shaped_bundle(store):
    bundle = build_bundle(store, "OGDC", LAST)
    groups = {i.id: group_of(i) for i in bundle.items}
    assert groups[f"OGDC-IND-{LAST}"] == 0 and groups[f"OGDC-PXCTX-{LAST}-20D"] == 1 and groups[f"MACRO-KSE100-{LAST}"] == 2
    assert all(g in range(6) for g in groups.values())


def test_macro_lines_say_how_old_the_value_is_at_as_of(store):
    bundle = build_bundle(store, "OGDC", LAST)
    lines = {s.item.id: s.line for s in select_context(bundle, 100000).selected}
    assert f"[age at as_of {LAST}: 100 days]" in lines["MACRO-BRENT-2026-08-03"]                    # the item's own text gives the age on its visible-from date
    assert "age at as_of" not in lines[f"MACRO-KSE100-{LAST}"]                                      # a value of the as_of day needs no age
    assert render_line(bundle.items[0]) == render_line(bundle.items[0], None)
