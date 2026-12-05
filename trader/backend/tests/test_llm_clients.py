import json

import httpx
import pytest

from app.llm import (AuthError, InvalidOutput, LLMUnavailable, ModelNotFound, ProviderUnreachable, RateLimited,
                     mask_secrets)
from app.llm.anthropic_client import AnthropicClient
from app.llm.core import RateLimiter, extract_json
from app.llm.openai_compat import BASE_URLS, OpenAICompatClient
from tests.llm_helpers import GOOD, KEY, Server, Verdict, chat_ok, error


def groq(server, sleeps=None, **kw):
    sleeps = sleeps if sleeps is not None else []
    return OpenAICompatClient(provider="groq", model="llama-x", api_key=KEY, temperature=0.2, timeout_s=5,
                              http=server.http(), sleep=sleeps.append, **kw)


# --- success and metadata --------------------------------------------------------------------------

def test_valid_output_returns_object_and_metadata():
    server = Server(chat_ok(GOOD))
    result = groq(server).complete_json_with_meta("sys", "usr", Verdict)
    assert result.parsed == Verdict(action="BUY", confidence=0.6)
    meta = result.meta
    assert (meta.provider, meta.model, meta.prompt_tokens, meta.completion_tokens, meta.attempts) == ("groq", "llama-x", 11, 7, 1)
    assert meta.latency_ms >= 0 and meta.cached is False


def test_complete_json_returns_only_the_object():
    assert groq(Server(chat_ok(GOOD))).complete_json("s", "u", Verdict) == Verdict(action="BUY", confidence=0.6)


def test_request_goes_to_the_provider_base_url_with_bearer_key_and_json_schema_first():
    server = Server(chat_ok(GOOD))
    groq(server).complete_json("sys", "usr", Verdict)
    (request,) = server.requests
    assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = server.bodies()[0]
    assert body["model"] == "llama-x" and body["temperature"] == 0.2
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["name"] == "Verdict"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_base_urls_for_the_four_openai_compatible_providers():
    assert BASE_URLS == {"groq": "https://api.groq.com/openai/v1",
                         "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
                         "openrouter": "https://openrouter.ai/api/v1",
                         "openai": "https://api.openai.com/v1"}


def test_fenced_and_think_wrapped_json_is_accepted():
    reply = "<think>hmm</think>\n```json\n" + json.dumps(GOOD) + "\n```"
    assert groq(Server(chat_ok(reply))).complete_json("s", "u", Verdict).action == "BUY"
    assert extract_json('Sure! {"a": 1} Hope that helps') == '{"a": 1}'


# --- structured-output fallback -----------------------------------------------------------------------

def test_falls_back_to_json_mode_then_text_when_the_provider_rejects_the_format():
    server = Server(error(400, "response_format json_schema is not supported by this model"),
                    error(400, "response_format json_object is not supported"), chat_ok(GOOD))
    client = groq(server)
    assert client.complete_json("sys", "usr", Verdict).action == "BUY"
    first, second, third = server.bodies()
    assert first["response_format"]["type"] == "json_schema"
    assert second["response_format"] == {"type": "json_object"} and "JSON schema" in second["messages"][0]["content"]
    assert "response_format" not in third and "JSON schema" in third["messages"][0]["content"]
    assert client.mode == "text"                    # remembered: the next call starts there
    server.responses.append(chat_ok(GOOD))
    client.complete_json("sys", "usr", Verdict)
    assert "response_format" not in server.bodies()[-1]


# --- corrective retry -------------------------------------------------------------------------------------

def test_invalid_output_is_re_asked_once_with_the_validation_error_appended():
    server = Server(chat_ok({"action": "BUY"}, 10, 5), chat_ok(GOOD, 20, 6))
    result = groq(server).complete_json_with_meta("sys", "original question", Verdict)
    assert result.meta.attempts == 2 and (result.meta.prompt_tokens, result.meta.completion_tokens) == (30, 11)
    first, second = server.bodies()
    assert first["messages"][1]["content"] == "original question"
    retry = second["messages"][1]["content"]
    assert retry.startswith("original question") and "could not be used" in retry and "confidence" in retry


def test_output_still_invalid_after_the_retry_is_rejected():
    server = Server(chat_ok("not json at all"), chat_ok({"action": "BUY"}))
    with pytest.raises(InvalidOutput, match="after 2 attempts") as info:
        groq(server).complete_json("s", "u", Verdict)
    assert len(server.requests) == 2 and "Verdict" in str(info.value)


def test_a_cut_off_reply_is_reported_as_such():
    server = Server(chat_ok('{"action": "BU', finish="length"), chat_ok('{"action": "BU', finish="length"))
    with pytest.raises(InvalidOutput, match="cut off"):
        groq(server).complete_json("s", "u", Verdict)


# --- retry on 429 / 5xx -----------------------------------------------------------------------------------

def test_429_is_retried_with_exponential_backoff_then_succeeds():
    server, sleeps = Server(error(429, "slow down"), error(429, "slow down"), chat_ok(GOOD)), []
    assert groq(server, sleeps).complete_json("s", "u", Verdict).action == "BUY"
    assert sleeps == [1.0, 2.0] and len(server.requests) == 3


def test_retry_after_header_is_honoured():
    server, sleeps = Server(error(429, "slow", {"retry-after": "7"}), chat_ok(GOOD)), []
    groq(server, sleeps).complete_json("s", "u", Verdict)
    assert sleeps == [7.0]


def test_5xx_is_retried_and_gives_provider_unreachable_after_three_tries():
    server, sleeps = Server(error(503, "overloaded"), error(502, "bad gateway"), error(500, "boom")), []
    with pytest.raises(ProviderUnreachable, match="HTTP 500 after 3 tries"):
        groq(server, sleeps).complete_json("s", "u", Verdict)
    assert len(server.requests) == 3 and sleeps == [1.0, 2.0]


def test_persistent_429_raises_rate_limited_with_a_readable_message():
    server = Server(error(429, "quota"), error(429, "quota"), error(429, "quota", {"retry-after": "12"}))
    with pytest.raises(RateLimited, match="LLM_RPM") as info:
        groq(server, []).complete_json("s", "u", Verdict)
    assert info.value.retry_after_s == 12.0 and isinstance(info.value, LLMUnavailable)


def test_a_very_long_retry_after_is_not_waited_for():
    server, sleeps = Server(error(429, "daily limit", {"retry-after": "3600"})), []
    with pytest.raises(RateLimited, match="3600"):
        groq(server, sleeps).complete_json("s", "u", Verdict)
    assert sleeps == [] and len(server.requests) == 1


def test_timeout_and_connection_errors_become_provider_unreachable():
    with pytest.raises(ProviderUnreachable, match="LLM_TIMEOUT_S"):
        groq(Server(httpx.ReadTimeout("slow"))).complete_json("s", "u", Verdict)
    with pytest.raises(ProviderUnreachable, match="could not be reached"):
        groq(Server(httpx.ConnectError("refused"))).complete_json("s", "u", Verdict)


# --- auth and model errors ----------------------------------------------------------------------------------

def test_401_is_an_auth_error_that_names_the_env_variable():
    with pytest.raises(AuthError, match="GROQ_API_KEY") as info:
        groq(Server(error(401, "Invalid API Key"))).complete_json("s", "u", Verdict)
    assert info.value.code == "auth_error"


def test_wrong_model_name_lists_the_available_models():
    server = Server(error(404, "The model `nope` does not exist"), models=["llama-a", "llama-b", "models/gemma"])
    client = OpenAICompatClient(provider="groq", model="nope", api_key=KEY, temperature=0.2, timeout_s=5,
                                http=server.http(), sleep=lambda s: None)
    with pytest.raises(ModelNotFound) as info:
        client.complete_json("s", "u", Verdict)
    text = str(info.value)
    assert "'nope'" in text and "llama-a" in text and "llama-b" in text and "gemma" in text and "LLM_MODEL" in text
    assert info.value.available == ["llama-a", "llama-b", "gemma"]


def test_model_error_on_400_is_also_model_not_found_even_if_the_list_fails():
    server = Server(error(400, "google/nope is not a valid model ID"), error(500, "list failed"), error(500, "x"),
                    error(500, "y"))
    client = groq(server)
    with pytest.raises(ModelNotFound, match="could not be fetched"):
        client.complete_json("s", "u", Verdict)


def test_other_4xx_is_a_plain_unavailable_with_the_server_text():
    server = Server(error(400, "bad"), error(400, "still bad"), error(400, "worst"))
    with pytest.raises(LLMUnavailable, match="HTTP 400: worst"):
        groq(server).complete_json("s", "u", Verdict)


# --- keys are never shown --------------------------------------------------------------------------------------

def test_key_is_masked_in_error_messages_and_repr():
    server = Server(error(401, f"Incorrect API key provided: {KEY}. See docs."))
    client = groq(server)
    with pytest.raises(AuthError) as info:
        client.complete_json("s", "u", Verdict)
    assert KEY not in str(info.value) and "***" in str(info.value)
    assert KEY not in repr(client) and KEY not in client.name


@pytest.mark.parametrize("text", [
    "token gsk_abcdefghijklmnop failed", "key AIzaSyA1234567890abcdefghij bad", "sk-or-v1-abcdef123456 no",
    "sk-ant-api03-abcdef123456 no", "Authorization: Bearer abcdefghijkl", "sk-abc****wxyz",
])
def test_mask_secrets_removes_key_shaped_strings(text):
    masked = mask_secrets(text)
    assert "***" in masked
    for fragment in ("abcdefghijklmnop", "A1234567890abcdef", "abcdef123456", "abcdefghijkl", "abc****wxyz"):
        assert fragment not in masked


def test_exact_secret_is_masked_even_without_a_known_shape():
    assert "hunter2hunter2" not in mask_secrets("the key hunter2hunter2 leaked", "hunter2hunter2")


def test_provider_error_body_with_the_key_does_not_leak_through_the_exception_chain_message():
    server = Server(error(500, f"upstream saw {KEY}"), error(500, f"upstream saw {KEY}"), error(500, f"upstream saw {KEY}"))
    with pytest.raises(ProviderUnreachable) as info:
        groq(server).complete_json("s", "u", Verdict)
    assert KEY not in str(info.value)


# --- rate limiter ---------------------------------------------------------------------------------------------------

def test_rate_limiter_waits_when_the_per_minute_budget_is_used():
    now, waits = [0.0], []

    def sleep(s):
        waits.append(s)
        now[0] += s

    limiter = RateLimiter(2, clock=lambda: now[0], sleep=sleep)
    limiter.acquire()
    now[0] = 10
    limiter.acquire()
    limiter.acquire()                          # third request inside the minute: must wait until the first one expires
    assert waits == [50.0]


def test_rate_limiter_zero_means_unlimited():
    waits = []
    limiter = RateLimiter(0, sleep=waits.append)
    for _ in range(100):
        limiter.acquire()
    assert waits == []


# --- anthropic -----------------------------------------------------------------------------------------------------------

def anthropic(server, **kw):
    return AnthropicClient(model="claude-x", api_key="sk-ant-TESTKEY12345", temperature=0.2, timeout_s=5,
                           http=server.http(), sleep=lambda s: None, **kw)


def tool_reply(payload, stop="tool_use"):
    return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}, {"type": "tool_use", "name": "respond",
                                                                                   "input": payload}],
                                     "stop_reason": stop, "usage": {"input_tokens": 21, "output_tokens": 9}})


def test_anthropic_forces_a_tool_call_and_reads_tool_input_and_usage():
    server = Server(tool_reply(GOOD))
    result = anthropic(server).complete_json_with_meta("sys", "usr", Verdict)
    assert result.parsed.action == "BUY" and (result.meta.prompt_tokens, result.meta.completion_tokens) == (21, 9)
    (request,) = server.requests
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == "sk-ant-TESTKEY12345" and request.headers["anthropic-version"]
    body = server.bodies()[0]
    assert body["tool_choice"] == {"type": "tool", "name": "respond"}
    assert body["tools"][0]["input_schema"]["properties"]["action"]
    assert body["system"] == "sys" and body["messages"] == [{"role": "user", "content": "usr"}]


def test_anthropic_corrective_retry_and_errors():
    server = Server(tool_reply({"action": "BUY"}), tool_reply(GOOD))
    assert anthropic(server).complete_json_with_meta("s", "u", Verdict).meta.attempts == 2
    with pytest.raises(AuthError, match="ANTHROPIC_API_KEY"):
        anthropic(Server(error(401, "invalid x-api-key"))).complete_json("s", "u", Verdict)


def test_anthropic_drops_temperature_if_the_model_rejects_it():
    server = Server(error(400, "`temperature` is deprecated for this model"), tool_reply(GOOD))
    anthropic(server).complete_json("s", "u", Verdict)
    first, second = server.bodies()
    assert "temperature" in first and "temperature" not in second


def test_model_in_the_list_but_refused_shows_the_servers_own_reason():
    reason = "This model models/old-flash is no longer available to new users. Use new-flash."
    server = Server(error(404, reason), models=["old-flash", "new-flash"])
    client = OpenAICompatClient(provider="gemini", model="old-flash", api_key=KEY, temperature=0.2, timeout_s=5,
                                http=server.http(), sleep=lambda s: None)
    with pytest.raises(ModelNotFound) as info:
        client.complete_json("s", "u", Verdict)
    assert "no longer available to new users" in str(info.value) and "was refused" in str(info.value)
