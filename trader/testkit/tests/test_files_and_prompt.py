"""The committed question and outcome files, the prompt, the schema, and the rule that no outcome ever reaches a model."""

import re
from collections import Counter
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from testkit import schema
from testkit.prompt import prompt_sha, render, template_text
from testkit.schema import Answer, Question, load_outcomes, load_questions, save_answer
from testkit.tests.kit_helpers import answer, question

KIT = Path(schema.__file__).parent


def test_thirty_questions_six_tickers_five_dates_and_ten_per_horizon():
    qs = list(load_questions().values())
    assert len(qs) == 30
    assert len({q.ticker for q in qs}) == 6 and len({q.as_of for q in qs}) == 5
    assert Counter(q.horizon_days for q in qs) == {1: 10, 2: 10, 5: 10}
    assert len({(q.ticker, q.as_of) for q in qs}) == 30
    assert len({q.snapshot_items_sha256 for q in qs}) == 1


def test_every_outcome_matches_its_question_and_is_dated_after_as_of():
    qs, outs = load_questions(), load_outcomes()
    assert set(qs) == set(outs)
    for qid, q in qs.items():
        o = outs[qid]
        assert (o.ticker, o.as_of, o.horizon_days) == (q.ticker, q.as_of, q.horizon_days)
        assert o.end_date > q.as_of and o.base_date == q.as_of
        assert o.snapshot_items_sha256 == q.snapshot_items_sha256


def test_questions_hold_inputs_only_no_outcome_field():
    outcome_only = set(load_outcomes()["Q01"].model_dump()) - set(Question.model_fields)
    assert {"move_pct", "end_close", "end_date", "direction", "base_close"} <= outcome_only
    line = (KIT / "questions.jsonl").read_text(encoding="utf-8")
    for k in ("move_pct", "end_close", "end_date", "realised"):
        assert k not in line


def test_no_rendered_prompt_contains_an_outcome_value():
    outs = load_outcomes()
    for qid, q in load_questions().items():
        text = render(q)
        o = outs[qid]
        for value in (str(o.move_pct), str(o.end_close), o.end_date.isoformat()):
            assert value not in text, f"{qid}: outcome value {value} appears in the prompt"
        assert q.as_of.isoformat() in text and q.ticker in text


@pytest.mark.parametrize("module", ["prompt", "app_runner", "import_responses", "dryrun", "blind", "check", "make_questions"])
def test_only_the_scorer_and_the_report_open_outcomes(module):
    """Static check: these modules never import the outcome loader or the outcome path (make_questions WRITES them, so it is the one exception below)."""
    src = (KIT / f"{module}.py").read_text(encoding="utf-8")
    if module == "make_questions":
        assert "load_outcomes" not in src
        return
    assert "load_outcomes" not in src and "OUTCOMES" not in src


def test_prompt_has_the_rules_and_every_field_is_filled():
    t = template_text()
    for must in ("Use only information that was public on or before", "Use only information you can cite", "abstain", "confidence", "claims", "fact_date", "source"):
        assert must in t
    q = question()
    out = render(q)
    assert "{{" not in out and q.as_of.isoformat() in out and "OGDC" in out and str(q.horizon_days) in out
    assert prompt_sha(q) == prompt_sha(q) and prompt_sha(q) != prompt_sha(question(horizon=5))


def test_template_has_no_guaranteed_return_wording():
    text = (KIT / "baseline_prompt.md").read_text(encoding="utf-8").lower()
    for bad in ("guarantee", "risk-free", "sure profit", "can't lose"):
        assert bad not in text


def test_answer_schema_rules():
    assert answer().call == "up" and answer(abstained=True).call == "hold"
    with pytest.raises(ValidationError):
        answer(direction=None)                                    # an ok answer needs a direction
    with pytest.raises(ValidationError):
        Answer(question_id="Q01", source="claude", run=1, model_name="m", asked_at_utc=datetime(2026, 11, 14), direction="up", confidence=0.5)   # naive time
    with pytest.raises(ValidationError):
        answer(source="gemini")
    with pytest.raises(ValidationError):
        Answer(question_id="Q01", source="claude", run=1, model_name="m", asked_at_utc=answer().asked_at_utc, status="unparseable")   # no raw text kept
    with pytest.raises(ValidationError):
        answer(conf=1.5)


def test_an_answer_is_never_overwritten(tmp_path):
    save_answer(tmp_path, answer())
    with pytest.raises(FileExistsError):
        save_answer(tmp_path, answer())


def test_the_responses_folder_holds_no_stand_in_answers():
    """Nothing from a fake or dry-run model may sit in responses/ (and no chat answer is invented here)."""
    for p in (KIT / "responses").glob("*/*.json"):
        a = Answer.model_validate_json(p.read_text(encoding="utf-8"))
        assert not re.search(r"fake|dryrun|dry-run|scripted", a.model_name, re.I), p
