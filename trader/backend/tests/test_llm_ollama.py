# Adapted from Multi_Agent_Portfolio_Management_Backend/tests/test_llm_chat.py (commit ac2b73f): same cases (request body,
# think-block stripping, timing fields, model missing, one corrective retry), now over a mocked httpx transport and Pydantic.
import json

import httpx
import pytest

from app.llm import InvalidOutput, LLMUnavailable, ModelNotFound, ProviderUnreachable
from app.llm.ollama import OllamaClient
from tests.llm_helpers import GOOD, Server, Verdict

OK = json.dumps(GOOD)


def reply(content, **extra):
    """A non-streaming /api/chat body, shaped like the one in Ollama's API reference (durations in nanoseconds)."""
    body = {"model": "qwen3:8b", "message": {"role": "assistant", "content": content}, "done": True,
            "done_reason": "stop", "total_duration": 2_500_000_000, "prompt_eval_count": 31, "eval_count": 20}
    body.update(extra)
    return httpx.Response(200, json=body)


def ollama(server, **kw):
    return OllamaClient(model="qwen3:8b", base_url="http://mac:11434/", temperature=0.2, timeout_s=5, http=server.http(),
                        sleep=lambda s: None, **kw)


def test_request_has_think_false_the_schema_options_and_keep_alive():
    server = Server(reply(OK))
    ollama(server, num_ctx=4096, num_predict=256, keep_alive="10m").complete_json("sys", "usr", Verdict)
    (request,) = server.requests
    body = server.bodies()[0]
    assert str(request.url) == "http://mac:11434/api/chat"
    assert body["stream"] is False and body["think"] is False and body["keep_alive"] == "10m"
    assert body["format"]["properties"]["action"] and body["model"] == "qwen3:8b"
    assert body["options"] == {"temperature": 0.2, "num_ctx": 4096, "num_predict": 256}
    assert body["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}]


def test_success_reads_token_counts():
    result = ollama(Server(reply(OK))).complete_json_with_meta("s", "u", Verdict)
    assert result.parsed.action == "BUY"
    assert (result.meta.provider, result.meta.prompt_tokens, result.meta.completion_tokens) == ("ollama", 31, 20)


def test_missing_counts_give_none_not_a_guess():
    body = {"message": {"content": OK}, "done": True}
    meta = ollama(Server(httpx.Response(200, json=body))).complete_json_with_meta("s", "u", Verdict).meta
    assert meta.prompt_tokens is None and meta.completion_tokens is None


@pytest.mark.parametrize("content", [f"<think>Let me think.</think>\n{OK}", f"<think>\nl1\nl2\n</think>{OK}",
                                     f"<THINK></THINK>  {OK}  "])
def test_think_block_is_stripped_before_parsing(content):
    assert ollama(Server(reply(content))).complete_json("s", "u", Verdict).action == "BUY"


def test_invalid_reply_is_re_asked_once_then_rejected():
    server = Server(reply("nope"), reply(OK))
    assert ollama(server).complete_json_with_meta("s", "u", Verdict).meta.attempts == 2
    assert "could not be used" in server.bodies()[1]["messages"][1]["content"]
    with pytest.raises(InvalidOutput, match="after 2 attempts"):
        ollama(Server(reply("nope"), reply("still nope"))).complete_json("s", "u", Verdict)


def test_cut_off_reply_is_reported():
    server = Server(reply('{"action"', done_reason="length"), reply('{"action"', done_reason="length"))
    with pytest.raises(InvalidOutput, match="cut off"):
        ollama(server).complete_json("s", "u", Verdict)


def test_404_means_model_not_pulled_and_says_how_to_pull_it():
    server = Server(httpx.Response(404, json={"error": "model 'qwen3:8b' not found"}))
    server.models = None
    routed = Server(httpx.Response(404, json={"error": "model 'qwen3:8b' not found"}),
                    httpx.Response(200, json={"models": [{"name": "llama3:8b"}]}))
    with pytest.raises(ModelNotFound, match="ollama pull qwen3:8b") as info:
        ollama(routed).complete_json("s", "u", Verdict)
    assert "llama3:8b" in str(info.value) and isinstance(info.value, LLMUnavailable)


def test_unreachable_server_says_so():
    with pytest.raises(ProviderUnreachable, match="could not be reached"):
        ollama(Server(httpx.ConnectError("refused"))).complete_json("s", "u", Verdict)


def test_health_checks_that_the_model_is_pulled():
    tags = httpx.Response(200, json={"models": [{"name": "qwen3:8b"}]})
    assert ollama(Server(tags)).health().model_available is True
    other = httpx.Response(200, json={"models": [{"name": "llama3:8b"}]})
    health = ollama(Server(other)).health()
    assert health.reachable is True and health.model_available is False and "ollama pull" in health.message
