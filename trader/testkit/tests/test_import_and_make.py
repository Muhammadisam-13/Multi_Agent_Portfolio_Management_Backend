"""Import of pasted chat answers, and the question builder on a small synthetic store."""

import json
from datetime import date

import pytest

from testkit import import_responses as imp
from testkit import make_questions as mq
from testkit.schema import Answer, load_answers, realised_direction
from tests.evidence_helpers import make_store

GOOD = {"direction": "up", "abstain": False, "confidence": 0.6, "expected_move_pct": 1.2,
        "claims": [{"text": "OGDC closed at 100.00 PKR.", "source": "PSX Data Portal https://dps.psx.com.pk", "fact_date": "2026-10-30"},
                   {"text": "Oil prices rose.", "source": "Reuters", "fact_date": "2026-10-29"}]}


def reply(obj=GOOD, fence=True, chatter=True) -> str:
    body = json.dumps(obj)
    if fence:
        body = "```json\n" + body + "\n```"
    return ("Sure, here is my answer.\n" if chatter else "") + body + ("\nHope that helps." if chatter else "")


def test_parse_fenced_and_bare_json_and_chatter():
    for fence in (True, False):
        fields, notes = imp.parse_reply(reply(fence=fence))
        assert fields["direction"] == "up" and fields["confidence"] == 0.6 and len(fields["claims"]) == 2
        assert fields["claims"][0].fact_date == date(2026, 10, 30) and notes == []


def test_braces_inside_strings_do_not_break_the_extraction():
    obj = dict(GOOD, claims=[{"text": "A {braced} note", "source": "x", "fact_date": "2026-10-30"}])
    fields, _ = imp.parse_reply("text " + json.dumps(obj) + " end")
    assert fields["claims"][0].text == "A {braced} note"


def test_abstain_with_a_direction_is_recorded_as_an_abstention_with_a_note():
    fields, notes = imp.parse_reply(reply(dict(GOOD, abstain=True)))
    assert fields["abstained"] and fields["direction"] == "flat" and notes


def test_bad_fact_date_is_kept_undated_with_a_note():
    obj = dict(GOOD, claims=[{"text": "x claim", "source": "s", "fact_date": "last Tuesday"}])
    fields, notes = imp.parse_reply(reply(obj))
    assert fields["claims"][0].fact_date is None and "fact_date" in notes[0]


@pytest.mark.parametrize("bad", [dict(GOOD, confidence=70), dict(GOOD, direction="sideways"), dict(GOOD, abstain="maybe"), dict(GOOD, claims="none"),
                                 dict(GOOD, claims=[{"source": "x"}])])
def test_invalid_answers_raise_a_readable_reason(bad):
    with pytest.raises(ValueError):
        imp.parse_reply(reply(bad))


def test_unparseable_answers_are_recorded_not_dropped():
    a = imp.build_answer("I cannot predict markets.", "Q01", 1, "claude", "m", "free", False, imp._when("2026-11-14T09:30:00Z"))
    assert a.status == "unparseable" and a.raw_text == "I cannot predict markets." and a.problem
    b = imp.build_answer(reply(dict(GOOD, confidence=7)), "Q01", 1, "claude", "m", "free", False, imp._when("2026-11-14T09:30:00Z"))
    assert b.status == "unparseable" and "confidence" in b.problem


def test_cli_stores_one_answer_with_its_metadata(tmp_path):
    f = tmp_path / "r.txt"
    f.write_text(reply(), encoding="utf-8")
    root = tmp_path / "responses"
    args = ["--source", "claude", "--model", "Claude Test 1", "--plan", "free", "--web-search", "no", "--asked-at", "2026-11-14T09:30:00Z"]
    assert imp.main(args + ["--question", "Q01", "--run", "1", "--file", str(f)], root=root) == 0
    (a,) = load_answers(root)
    assert (a.question_id, a.source, a.run, a.model_name, a.plan, a.web_search) == ("Q01", "claude", 1, "Claude Test 1", "free", False)
    assert a.prompt_sha256 and a.asked_at_utc.tzinfo is not None
    assert imp.main(args + ["--question", "Q01", "--run", "1", "--file", str(f)], root=root) == 1        # never overwritten


@pytest.mark.parametrize("drop", ["--model", "--plan", "--web-search", "--asked-at"])
def test_cli_refuses_an_answer_without_its_metadata(tmp_path, drop):
    f = tmp_path / "r.txt"
    f.write_text(reply(), encoding="utf-8")
    args = {"--model": "m", "--plan": "free", "--web-search": "no", "--asked-at": "2026-11-14T09:30:00Z"}
    argv = ["--source", "claude", "--question", "Q01", "--run", "1", "--file", str(f)]
    for k, v in args.items():
        if k != drop:
            argv += [k, v]
    with pytest.raises(SystemExit):
        imp.main(argv, root=tmp_path / "r")


def test_cli_refuses_a_time_without_a_zone(tmp_path):
    f = tmp_path / "r.txt"
    f.write_text(reply(), encoding="utf-8")
    with pytest.raises(SystemExit):
        imp.main(["--source", "claude", "--model", "m", "--plan", "free", "--web-search", "no", "--asked-at", "2026-11-14T09:30:00", "--question", "Q01", "--run", "1",
                  "--file", str(f)], root=tmp_path / "r")


def test_batch_file_with_several_blocks(tmp_path):
    f = tmp_path / "b.txt"
    f.write_text(f"=== Q01 run 1 ===\n{reply()}\n=== Q02 run 1 @ 2026-11-15T10:00:00Z ===\nno json here\n", encoding="utf-8")
    root = tmp_path / "responses"
    assert imp.main(["--source", "chatgpt", "--model", "GPT test", "--plan", "plus", "--web-search", "yes", "--asked-at", "2026-11-14T09:30:00Z", "--batch", str(f)], root=root) == 0
    got = {a.question_id: a for a in load_answers(root)}
    assert got["Q01"].status == "ok" and got["Q02"].status == "unparseable"
    assert got["Q02"].asked_at_utc.day == 15 and got["Q01"].web_search is True


# --- question builder --------------------------------------------------------------------------------------------

def test_builder_computes_outcomes_from_the_stored_closes_and_cycles_horizons(tmp_path):
    store = make_store(tmp_path)
    qs, outs = mq.build(store, tickers=("OGDC", "HBL"), targets=(date(2026, 9, 16), date(2026, 9, 30), date(2026, 10, 14)))
    assert [q.id for q in qs] == [f"Q0{n}" for n in range(1, 7)]
    assert [q.horizon_days for q in qs] == [1, 2, 5, 2, 5, 1]                      # (ticker index + date index) % 3
    series = dict(mq.price_series(store, "OGDC"))
    days = sorted(series)
    q, o = qs[0], outs[0]
    end = days[days.index(q.as_of) + q.horizon_days]
    assert o.base_date == q.as_of and o.end_date == end
    assert o.move_pct == pytest.approx((series[end] / series[q.as_of] - 1) * 100, abs=1e-3)
    assert o.direction == realised_direction(o.move_pct) and o.band_pct == 0.5
    assert all(x.snapshot_items_sha256 == "synthetic-2026-11-11" for x in qs + outs)


def test_builder_refuses_a_question_without_enough_later_prices(tmp_path):
    store = make_store(tmp_path)
    with pytest.raises(ValueError, match="trading days of prices after"):
        mq.build(store, tickers=("OGDC",), targets=(date(2026, 11, 11),))             # the synthetic data ends on 2026-11-11: no later close


def test_dates_snap_to_a_common_trading_day(tmp_path):
    store = make_store(tmp_path)
    days = mq.common_dates(store, ("OGDC", "HBL"))
    assert mq.pick_dates(days, (date(2026, 9, 19),))[0] == date(2026, 9, 18)         # a Saturday snaps back to the Friday


def test_question_text_states_the_band_and_the_horizon():
    t = mq.question_text("OGDC", date(2026, 10, 30), 5)
    assert "5 trading days" in t and "0.5 %" in t and "OGDC" in t
    assert Answer  # imported for the type only
