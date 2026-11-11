import json

import pytest
from pydantic import BaseModel

from app.core.config import Settings
from app.llm import LLM, BadOutput, FakeLLM, LLMUnavailable, get_llm


class Verdict(BaseModel):
    action: str
    confidence: float


class Other(BaseModel):
    note: str


def test_fake_satisfies_protocol():
    assert isinstance(FakeLLM(), LLM)
    assert FakeLLM(name="fake:scripted").name == "fake:scripted"


def test_returns_scripted_responses_in_order_and_validates_them():
    llm = FakeLLM([Verdict(action="BUY", confidence=0.6),
                   {"action": "HOLD", "confidence": 0.5},
                   json.dumps({"action": "SELL", "confidence": 0.4})])
    out = [llm.complete_json("sys", f"q{i}", Verdict) for i in range(3)]
    assert [v.action for v in out] == ["BUY", "HOLD", "SELL"]
    assert all(isinstance(v, Verdict) for v in out)
    assert llm.remaining == 0


def test_records_every_call():
    llm = FakeLLM([{"action": "BUY", "confidence": 0.6}])
    llm.complete_json("system text", "user text", Verdict)
    assert llm.calls == [("system text", "user text", Verdict)]


@pytest.mark.parametrize("bad", [{"action": "BUY"}, '{"action": "BUY", "confidence": "high"}', "not json"])
def test_reply_not_matching_schema_raises_bad_output(bad):
    with pytest.raises(BadOutput):
        FakeLLM([bad]).complete_json("s", "u", Verdict)


def test_scripted_model_of_wrong_type_raises_bad_output():
    with pytest.raises(BadOutput, match="does not match"):
        FakeLLM([Other(note="x")]).complete_json("s", "u", Verdict)


def test_scripted_exception_is_raised():
    with pytest.raises(LLMUnavailable, match="down"):
        FakeLLM([LLMUnavailable("provider down")]).complete_json("s", "u", Verdict)


def test_running_out_of_scripted_responses_fails_loudly():
    llm = FakeLLM([])
    with pytest.raises(AssertionError, match="no scripted response left"):
        llm.complete_json("s", "u", Verdict)
    assert len(llm.calls) == 1


def test_factory_returns_fake_for_fake_provider():
    llm = get_llm(Settings(_env_file=None))
    assert isinstance(llm, FakeLLM)
    assert llm.name == "fake"


def test_factory_refuses_providers_not_built_yet():
    with pytest.raises(LLMUnavailable, match="not implemented yet"):
        get_llm(Settings(_env_file=None, llm_provider="groq"))
