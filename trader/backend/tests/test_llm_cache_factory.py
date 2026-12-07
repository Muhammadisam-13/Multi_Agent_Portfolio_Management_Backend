import json

import pytest
from pydantic import BaseModel, SecretStr

from app.core.config import Settings
from app.llm import (AuthError, FakeLLM, InvalidOutput, LLMUnavailable, ProviderUnreachable, get_llm)
from app.llm.anthropic_client import AnthropicClient
from app.llm.cache import CachingLLM, cache_key
from app.llm.ollama import OllamaClient
from app.llm.openai_compat import OpenAICompatClient
from app.llm.testing import FlakyLLM
from tests.llm_helpers import GOOD, Server, Verdict, chat_ok

GOOD_V = Verdict(action="BUY", confidence=0.6)


# --- cache -------------------------------------------------------------------------------------------------------

def cached(inner, tmp_path):
    return CachingLLM(inner, tmp_path / "llm", 0.2)


def test_cache_miss_then_hit_costs_nothing_the_second_time(tmp_path):
    fake = FakeLLM([GOOD_V])                       # only one scripted answer: a second real call would raise
    llm = cached(fake, tmp_path)
    first = llm.complete_json_with_meta("sys", "usr", Verdict)
    second = llm.complete_json_with_meta("sys", "usr", Verdict)
    assert first.parsed == second.parsed == GOOD_V
    assert (first.meta.cached, second.meta.cached) == (False, True)
    assert (llm.misses, llm.hits, len(fake.calls)) == (1, 1, 1)
    assert len(list((tmp_path / "llm").glob("*.json"))) == 1


def test_any_change_in_the_request_is_a_miss(tmp_path):
    class Other(BaseModel):
        action: str
        confidence: float

    fake = FakeLLM([dict(GOOD)] * 4)
    llm = cached(fake, tmp_path)
    llm.complete_json("sys", "usr", Verdict)
    llm.complete_json("sys2", "usr", Verdict)
    llm.complete_json("sys", "usr2", Verdict)
    llm.complete_json("sys", "usr", Other)
    assert llm.misses == 4 and llm.hits == 0
    a = cache_key("groq", "m", "s", "u", Verdict, 0.2)
    assert a != cache_key("groq", "m", "s", "u", Verdict, 0.3)       # temperature
    assert a != cache_key("gemini", "m", "s", "u", Verdict, 0.2)     # provider
    assert a != cache_key("groq", "m2", "s", "u", Verdict, 0.2)      # model


def test_failures_are_never_cached(tmp_path):
    fake = FakeLLM([ProviderUnreachable("down"), GOOD_V])
    llm = cached(fake, tmp_path)
    with pytest.raises(ProviderUnreachable):
        llm.complete_json("s", "u", Verdict)
    assert not list((tmp_path / "llm").glob("*")) if (tmp_path / "llm").exists() else True
    assert llm.complete_json("s", "u", Verdict) == GOOD_V          # the retry reached the model, not a cached failure


def test_corrupt_cache_file_is_a_miss_not_an_error(tmp_path):
    fake = FakeLLM([GOOD_V])
    llm = cached(fake, tmp_path)
    (tmp_path / "llm").mkdir()
    (tmp_path / "llm" / f"{cache_key('fake', 'fake', 's', 'u', Verdict, 0.2)}.json").write_text("{broken")
    assert llm.complete_json("s", "u", Verdict) == GOOD_V


def test_cache_through_a_real_client_makes_one_http_call(tmp_path):
    server = Server(chat_ok(GOOD))
    client = OpenAICompatClient(provider="groq", model="m", api_key="k" * 10, temperature=0.2, timeout_s=5, http=server.http())
    llm = cached(client, tmp_path)
    llm.complete_json("s", "u", Verdict)
    llm.complete_json("s", "u", Verdict)
    assert len(server.requests) == 1
    stored = json.loads(next((tmp_path / "llm").glob("*.json")).read_text())
    assert "k" * 10 not in json.dumps(stored)


# --- factory -------------------------------------------------------------------------------------------------------

def settings(tmp_path, **kw):
    return Settings(_env_file=None, data_dir=tmp_path, **kw)


@pytest.mark.parametrize("provider,cls", [("groq", OpenAICompatClient), ("gemini", OpenAICompatClient),
                                          ("openrouter", OpenAICompatClient), ("anthropic", AnthropicClient),
                                          ("ollama", OllamaClient)])
def test_factory_builds_each_provider(tmp_path, provider, cls):
    keys = {f"{p}_api_key": SecretStr("key-123456") for p in ("groq", "gemini", "openrouter", "anthropic")}
    llm = get_llm(settings(tmp_path, llm_provider=provider, llm_model="some-model", llm_cache=False, **keys))
    assert isinstance(llm, cls) and llm.provider == provider and llm.model == "some-model"
    assert llm.name == f"{provider}:some-model"
    assert "key-123456" not in repr(llm)


def test_factory_passes_the_context_window_to_ollama(tmp_path):
    base = dict(llm_provider="ollama", llm_model="m", llm_cache=False)
    assert get_llm(settings(tmp_path, **base)).num_ctx == 8192
    assert get_llm(settings(tmp_path, ollama_num_ctx=6000, **base)).num_ctx == 6000


def test_factory_wraps_in_the_cache_by_default_and_not_for_fake(tmp_path):
    s = settings(tmp_path, llm_provider="groq", llm_model="m", groq_api_key=SecretStr("key-123456"))
    llm = get_llm(s)
    assert isinstance(llm, CachingLLM) and llm.directory == tmp_path / "cache" / "llm"
    assert isinstance(get_llm(settings(tmp_path)), FakeLLM)
    assert not isinstance(get_llm(s, use_cache=False), CachingLLM)


def test_factory_missing_key_is_an_auth_error_that_names_the_variable(tmp_path):
    with pytest.raises(AuthError, match="GROQ_API_KEY is empty"):
        get_llm(settings(tmp_path, llm_provider="groq", llm_model="m"))


def test_factory_missing_model_is_a_clear_error(tmp_path):
    with pytest.raises(LLMUnavailable, match="LLM_MODEL is empty"):
        get_llm(settings(tmp_path, llm_provider="gemini", gemini_api_key=SecretStr("key-123456")))


def test_factory_unknown_provider_is_a_clear_error(tmp_path):
    bad = Settings.model_construct(llm_provider="skynet", llm_model="x")
    with pytest.raises(LLMUnavailable, match="Unknown LLM_PROVIDER 'skynet'.*groq"):
        get_llm(bad)
    with pytest.raises(ValueError):                  # and settings themselves refuse it earlier
        Settings(_env_file=None, llm_provider="skynet")


def test_settings_defaults_for_the_new_names(tmp_path):
    s = settings(tmp_path)
    assert (s.llm_temperature, s.llm_cache, s.llm_timeout_s, s.llm_rpm) == (0.2, True, 60.0, 10)


# --- fault injection -------------------------------------------------------------------------------------------------

def test_flaky_fails_n_times_then_passes_through():
    llm = FlakyLLM(FakeLLM([GOOD_V]), fail_times=2)
    for _ in range(2):
        with pytest.raises(ProviderUnreachable, match="injected"):
            llm.complete_json("s", "u", Verdict)
    assert llm.complete_json("s", "u", Verdict) == GOOD_V and llm.calls == 3


def test_flaky_timeout_and_invalid_json_once():
    llm = FlakyLLM(FakeLLM([GOOD_V]), timeout_times=1, invalid_json_once=True)
    with pytest.raises(ProviderUnreachable, match="timeout"):
        llm.complete_json("s", "u", Verdict)
    assert llm.complete_json_with_meta("s", "u", Verdict).meta.attempts == 2
    llm.inner._responses.append(GOOD_V)
    assert llm.complete_json_with_meta("s", "u", Verdict).meta.attempts == 1


def test_flaky_can_raise_a_chosen_error():
    llm = FlakyLLM(FakeLLM(), fail_times=1, error=InvalidOutput("bad json"))
    with pytest.raises(InvalidOutput):
        llm.complete_json("s", "u", Verdict)


def test_fake_with_meta_reports_fake_provider():
    result = FakeLLM([GOOD_V], name="fake").complete_json_with_meta("s", "u", Verdict)
    assert (result.meta.provider, result.meta.attempts, result.parsed) == ("fake", 1, GOOD_V)
