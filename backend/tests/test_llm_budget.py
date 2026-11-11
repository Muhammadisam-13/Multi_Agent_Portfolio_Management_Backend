"""Token limiter, daily quota, fallback, metadata and health usage. FakeLLM, FlakyLLM and a mocked httpx transport only."""

import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.model import llm_dependency
from app.core.config import Settings, get_settings
from app.llm import FakeLLM, FallbackLLM, ModelNotFound, ProviderUnreachable, QuotaExhausted, RateLimited, get_llm
from app.llm.budget import TokenLimiter, UsageStore, estimate_tokens, get_usage_store, usage_path
from app.llm.openai_compat import OpenAICompatClient
from app.llm.testing import FlakyLLM
from app.main import create_app
from tests.llm_helpers import GOOD, KEY, Server, Verdict, chat_ok, error

DAY = 1_794_355_200          # 2026-11-11 00:00:00 UTC


class Clock:
    """A fake clock: sleeping advances it, so waits are instant and measurable."""

    def __init__(self, now=0.0):
        self.now, self.sleeps = now, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def groq(server, model="llama-x", **kw):
    return OpenAICompatClient(provider="groq", model=model, api_key=KEY, temperature=0.2, timeout_s=5,
                              http=server.http(), **kw)


# --- tokens per minute ---------------------------------------------------------------------------

def test_estimate_is_characters_over_four_plus_max_output():
    assert estimate_tokens("a" * 40, "b" * 8, max_output_tokens=100) == 112


def test_limiter_lets_calls_through_while_the_budget_lasts():
    clock = Clock()
    limiter = TokenLimiter(1000, "m", clock, clock.sleep)
    limiter.acquire(400)
    limiter.acquire(600)
    assert clock.sleeps == [] and limiter.used() == 1000


def test_limiter_waits_instead_of_failing_and_logs(caplog):
    clock = Clock()
    limiter = TokenLimiter(1000, "groq:m", clock, clock.sleep)
    limiter.acquire(700)
    clock.now = 20
    limiter.acquire(200)
    with caplog.at_level(logging.INFO, logger="app.llm"):
        limiter.acquire(500)                       # 900 used, needs 500: waits until the first 700 leave (t = 60)
    assert clock.sleeps == [40]
    assert clock.now == 60
    assert "groq:m" in caplog.text and "waiting 40.0 s" in caplog.text and "900 of 1,000" in caplog.text


def test_limiter_corrects_the_estimate_with_real_usage():
    clock = Clock()
    limiter = TokenLimiter(1000, "m", clock, clock.sleep)
    reservation = limiter.acquire(900)             # estimate: nearly everything
    limiter.correct(reservation, 100)              # real use was small
    limiter.acquire(800)
    assert clock.sleeps == [] and limiter.used() == 900


def test_limiter_with_zero_is_off_and_oversized_calls_do_not_wait_forever():
    clock = Clock()
    assert TokenLimiter(0, "m", clock, clock.sleep).acquire(10**6) is None
    big = TokenLimiter(1000, "m", clock, clock.sleep)
    big.acquire(5000)                              # clamped to the whole budget, goes at once on an empty window
    assert clock.sleeps == []


def test_client_reserves_then_corrects_with_the_providers_usage():
    clock = Clock()
    limiter = TokenLimiter(10_000, "groq:llama-x", clock, clock.sleep)
    client = groq(Server(chat_ok(GOOD, prompt=50, completion=30)), token_limiter=limiter, max_output_tokens=500)
    client.complete_json("sys", "usr", Verdict)
    assert limiter.used() == 80                    # not the estimate (which includes 500 for the answer)


def test_client_waits_when_the_minute_budget_is_gone():
    clock = Clock()
    limiter = TokenLimiter(1000, "groq:llama-x", clock, clock.sleep)
    limiter.acquire(1000)                          # the whole minute is used
    client = groq(Server(chat_ok(GOOD, prompt=10, completion=10)), token_limiter=limiter, max_output_tokens=100)
    client.complete_json("sys", "usr", Verdict)
    assert clock.sleeps == [60]


# --- max output tokens -----------------------------------------------------------------------------

def test_max_output_tokens_is_sent_on_every_call():
    server = Server(chat_ok("not json"), chat_ok(GOOD))
    groq(server, max_output_tokens=321).complete_json("s", "u", Verdict)   # invalid first answer: corrective retry
    assert [b["max_tokens"] for b in server.bodies()] == [321, 321]


def test_settings_defaults_and_fallback_parsing():
    s = Settings(_env_file=None)
    assert (s.llm_tpm, s.llm_tpd, s.llm_max_output_tokens, s.fallback_models) == (6000, 150000, 1200, [])
    assert Settings(_env_file=None, llm_fallback_models=" a, b ,,c ").fallback_models == ["a", "b", "c"]


# --- daily quota -------------------------------------------------------------------------------------

def store(tmp_path, now=DAY + 3600 * 19):
    return UsageStore(tmp_path / "cache" / "llm_usage.json", clock=lambda: now)


def test_usage_is_persisted_and_resets_the_next_day(tmp_path):
    s = store(tmp_path)
    s.add("groq", "m", 120)
    s.add("groq", "m", 30)
    s.add("groq", "other", 5)
    again = store(tmp_path)                                            # a new process reads the file
    assert (again.get("groq", "m").tokens, again.get("groq", "m").requests) == (150, 2)
    assert again.get("groq", "other").tokens == 5
    assert store(tmp_path, now=DAY + 86400 + 1).get("groq", "m").tokens == 0
    assert "2026-11-11" in (tmp_path / "cache" / "llm_usage.json").read_text(encoding="utf-8")


def test_a_broken_usage_file_counts_as_zero(tmp_path):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "llm_usage.json").write_text("{not json", encoding="utf-8")
    assert store(tmp_path).get("groq", "m").tokens == 0


def test_exhausted_daily_quota_raises_a_readable_error_naming_model_and_reset(tmp_path):
    s = store(tmp_path)                                               # 19:00 UTC: 5 h to reset
    s.add("groq", "llama-x", 1000)
    server = Server(chat_ok(GOOD))
    with pytest.raises(QuotaExhausted) as err:
        groq(server, usage=s, tpd=1000).complete_json("s", "u", Verdict)
    msg = str(err.value)
    assert "llama-x" in msg and "1,000 of 1,000" in msg and "00:00 UTC" in msg and "5 h 0 m" in msg and "LLM_TPD" in msg
    assert err.value.model == "llama-x" and err.value.resets_at.startswith("2026-11-12")
    assert KEY not in msg and server.requests == []                    # no request was sent


def test_usage_is_recorded_after_each_answer(tmp_path):
    s = store(tmp_path)
    groq(Server(chat_ok(GOOD, prompt=40, completion=10)), usage=s, tpd=1000).complete_json("s", "u", Verdict)
    assert (s.get("groq", "llama-x").tokens, s.get("groq", "llama-x").requests) == (50, 1)


def test_without_a_reported_usage_the_estimate_is_recorded(tmp_path):
    s = store(tmp_path)
    reply = chat_ok(GOOD)
    body = reply.json()
    del body["usage"]
    import httpx
    groq(Server(httpx.Response(200, json=body)), usage=s, tpd=10**6, max_output_tokens=100).complete_json("s", "u", Verdict)
    assert s.get("groq", "llama-x").tokens >= 100


# --- fallback ----------------------------------------------------------------------------------------

class SameProvider(FakeLLM):
    """A FakeLLM that says it belongs to a given provider, to test the same-provider rule and the order."""

    def __init__(self, model, responses, provider="groq"):
        super().__init__(responses, name=model)
        self.provider = provider


def quota(model):
    return QuotaExhausted(f"quota {model}", "groq", model)


def test_fallback_tries_models_in_order_and_records_who_answered():
    a = SameProvider("a", [quota("a")])
    b = SameProvider("b", [RateLimited("429 b", "groq")])
    c = SameProvider("c", [GOOD])
    result = FallbackLLM([a, b, c]).complete_json_with_meta("s", "u", Verdict)
    assert result.parsed == Verdict(action="BUY", confidence=0.6)
    assert result.meta.model == "c" and result.meta.fallback_from == ("a", "b")
    assert (len(a.calls), len(b.calls), len(c.calls)) == (1, 1, 1)


def test_fallback_on_model_not_found_and_none_when_the_first_answers():
    first = SameProvider("a", [ModelNotFound("no a", "groq")])
    assert FallbackLLM([first, SameProvider("b", [GOOD])]).complete_json_with_meta("s", "u", Verdict).meta.model == "b"
    ok, spare = SameProvider("a", [GOOD]), SameProvider("b", [GOOD])
    result = FallbackLLM([ok, spare]).complete_json_with_meta("s", "u", Verdict)
    assert result.meta.fallback_from == () and spare.calls == []


def test_fallback_works_with_flaky_llm_and_logs_the_switch(caplog):
    flaky = FlakyLLM(SameProvider("a", [GOOD]), fail_times=1, error=RateLimited("429 after retries", "groq"))
    with caplog.at_level(logging.WARNING, logger="app.llm"):
        result = FallbackLLM([flaky, SameProvider("b", [GOOD])]).complete_json_with_meta("s", "u", Verdict)
    assert result.meta.model == "b" and "trying" in caplog.text and "RateLimited" in caplog.text


def test_other_errors_do_not_trigger_a_fallback():
    a = FlakyLLM(SameProvider("a", [GOOD]), fail_times=1, error=ProviderUnreachable("down", "groq"))
    b = SameProvider("b", [GOOD])
    with pytest.raises(ProviderUnreachable):
        FallbackLLM([a, b]).complete_json("s", "u", Verdict)
    assert b.calls == []


def test_when_every_model_fails_the_error_names_them_all():
    a, b = SameProvider("a", [quota("a")]), SameProvider("b", [quota("b")])
    with pytest.raises(QuotaExhausted) as err:
        FallbackLLM([a, b]).complete_json("s", "u", Verdict)
    assert "a: quota a" in str(err.value) and "b: quota b" in str(err.value)


def test_never_falls_back_across_providers():
    with pytest.raises(ValueError, match="one provider"):
        FallbackLLM([SameProvider("a", []), SameProvider("b", [], provider="gemini")])


def settings_for(tmp_path, **kw):
    return Settings(_env_file=None, data_dir=tmp_path, llm_provider="groq", llm_model="big", llm_fallback_models="big, small",
                    groq_api_key=SecretStr(KEY), llm_tpm=0, **kw)


def test_get_llm_builds_the_chain_and_a_refused_model_falls_through_to_the_next(tmp_path):
    server = Server(error(404, "model `big` does not exist"), chat_ok(GOOD, prompt=9, completion=3), models=["small"])
    llm = get_llm(settings_for(tmp_path, llm_cache=False), http=server.http())
    assert isinstance(llm, FallbackLLM) and [c.model for c in llm.clients] == ["big", "small"]   # duplicate "big" dropped
    result = llm.complete_json_with_meta("s", "u", Verdict)
    assert result.meta.model == "small" and result.meta.fallback_from == ("big",)
    assert [b["model"] for b in server.bodies()] == ["big", "small"]


def test_exhausted_daily_quota_of_the_first_model_moves_to_the_next_and_counts_per_model(tmp_path):
    s = settings_for(tmp_path, llm_cache=False, llm_tpd=100)
    get_usage_store(usage_path(tmp_path)).add("groq", "big", 100)
    server = Server(chat_ok(GOOD, prompt=20, completion=5))
    result = get_llm(s, http=server.http()).complete_json_with_meta("s", "u", Verdict)
    assert result.meta.model == "small" and result.meta.fallback_from == ("big",)
    assert get_usage_store(usage_path(tmp_path)).get("groq", "small").tokens == 25


def test_the_cache_keeps_the_fallback_record(tmp_path):
    server = Server(error(404, "model `big` does not exist"), chat_ok(GOOD), models=["small"])
    llm = get_llm(settings_for(tmp_path, llm_cache=True), http=server.http())
    first = llm.complete_json_with_meta("s", "u", Verdict)
    again = llm.complete_json_with_meta("s", "u", Verdict)
    assert first.meta.fallback_from == ("big",)
    assert again.meta.cached and again.meta.model == "small" and again.meta.fallback_from == ("big",)


# --- /model/health usage ----------------------------------------------------------------------------

def health_client(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, llm_provider="groq", llm_model="llama-x", groq_api_key=SecretStr(KEY),
                 llm_fallback_models="llama-y", llm_tpd=5000, llm_tpm=4000, llm_rpm=7, llm_max_output_tokens=900)
    llm = SameProvider("llama-x", [])
    app = create_app(s)
    app.dependency_overrides[get_settings] = lambda: s
    app.dependency_overrides[llm_dependency] = lambda: llm
    return TestClient(app), s


def test_health_returns_usage_and_limits_without_secrets(tmp_path):
    client, s = health_client(tmp_path)
    store_ = get_usage_store(usage_path(s.data_dir))
    store_.add("groq", "llama-x", 1234)
    store_.add("groq", "llama-x", 66)
    store_.add("groq", "llama-y", 999)                                 # another model: not counted
    resp = client.get("/model/health")
    assert resp.status_code == 200
    usage = resp.json()["usage"]
    assert usage["used_tokens"] == 1300 and usage["used_requests"] == 2
    assert (usage["tokens_per_day_limit"], usage["tokens_per_minute_limit"], usage["requests_per_minute_limit"],
            usage["max_output_tokens"]) == (5000, 4000, 7, 900)
    assert usage["fallback_models"] == ["llama-y"] and usage["resets_at"].endswith("+00:00")
    assert set(usage) == {"date", "used_tokens", "used_requests", "tokens_per_day_limit", "tokens_per_minute_limit",
                          "requests_per_minute_limit", "max_output_tokens", "resets_at", "fallback_models"}
    assert KEY not in resp.text


def test_health_usage_is_fresh_even_when_the_health_check_is_cached(tmp_path):
    client, s = health_client(tmp_path)
    assert client.get("/model/health").json()["usage"]["used_tokens"] == 0
    get_usage_store(usage_path(s.data_dir)).add("groq", "llama-x", 42)
    assert client.get("/model/health").json()["usage"]["used_tokens"] == 42   # served from the 30 s health cache
