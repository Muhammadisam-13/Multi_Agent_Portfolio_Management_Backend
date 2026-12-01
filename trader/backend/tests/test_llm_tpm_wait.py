"""Tokens-per-minute 429 (Prompt 7b, D37): wait for the reset (Retry-After, else the provider's "try again in", else 65 s; at most two waits) instead of failing,
and leave every other 429 as it was. Mocked transport, no network, no key."""

import logging

import httpx
import pytest

from app.llm import RateLimited
from app.llm.core import MAX_TPM_WAITS, TPM_WAIT_S, is_tpm_limit, tpm_wait_s
from app.llm.openai_compat import OpenAICompatClient
from tests.llm_helpers import GOOD, KEY, Server, Verdict, chat_ok, error


TPM = "Rate limit reached for model `openai/gpt-oss-120b` on tokens per minute (TPM): Limit 8000, Used 7500, Requested 3000. Please try again in 6.5s."


def client(server, sleeps):
    return OpenAICompatClient(provider="groq", model="llama-x", api_key=KEY, temperature=0.2, timeout_s=5, http=server.http(), sleep=sleeps.append)


def test_a_tokens_per_minute_429_waits_for_the_reset_and_asks_again(caplog):
    caplog.set_level(logging.WARNING, logger="app.llm")
    server, sleeps = Server(error(429, TPM, {"retry-after": "9"}), chat_ok(GOOD)), []
    assert client(server, sleeps).complete_json("s", "u", Verdict).action == "BUY"
    assert sleeps == [9.0] and len(server.requests) == 2                                         # Retry-After first
    assert any("tokens-per-minute limit" in m and "Waiting 9 s" in m and "wait 1 of 2" in m for m in caplog.messages)
    server, sleeps = Server(error(429, TPM), chat_ok(GOOD)), []
    client(server, sleeps).complete_json("s", "u", Verdict)
    assert sleeps == [7.5]                                                                        # else the provider's "try again in 6.5s" plus a second
    server, sleeps = Server(error(429, "Rate limit reached on tokens per minute (TPM)."), chat_ok(GOOD)), []
    client(server, sleeps).complete_json("s", "u", Verdict)
    assert sleeps == [TPM_WAIT_S] == [65.0]                                                       # else up to 65 s


def test_at_most_two_waits_then_the_usual_error_and_a_wait_does_not_use_up_a_try():
    server, sleeps = Server(error(429, TPM), error(429, TPM), error(429, TPM), error(429, TPM), error(429, TPM)), []
    with pytest.raises(RateLimited):
        client(server, sleeps).complete_json("s", "u", Verdict)
    assert MAX_TPM_WAITS == 2 and sleeps[:2] == [7.5, 7.5] and len(server.requests) == 2 + 3         # two waits, then the normal three tries
    server, sleeps = Server(error(429, TPM), error(429, TPM), chat_ok(GOOD)), []
    assert client(server, sleeps).complete_json("s", "u", Verdict).action == "BUY" and sleeps == [7.5, 7.5]


def test_only_a_per_minute_limit_is_waited_out():
    for message, headers in (("quota exceeded", None), ("Rate limit on tokens per day (TPD): Limit 200000", {"retry-after": "3600"}), (TPM, {"retry-after": "120"})):
        server, sleeps = Server(*[error(429, message, headers)] * 3), []
        with pytest.raises(RateLimited):
            client(server, sleeps).complete_json("s", "u", Verdict)
        assert len(server.requests) in (1, 3) and 65.0 not in sleeps and 120.0 not in sleeps
    assert is_tpm_limit(httpx.Response(429, json={"error": {"message": TPM}})) and not is_tpm_limit(httpx.Response(429, json={"error": {"message": "slow down"}}))
    assert tpm_wait_s(httpx.Response(429, headers={"retry-after": "70"}, json={"error": {"message": TPM}})) is None
