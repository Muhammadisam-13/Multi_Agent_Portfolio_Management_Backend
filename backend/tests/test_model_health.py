import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.model import HealthCache, llm_dependency
from app.core.config import Settings, get_settings
from app.llm import FakeLLM, ModelNotFound, ProviderUnreachable
from app.llm.base import ProviderHealth
from app.llm.openai_compat import OpenAICompatClient
from app.llm.selftest import main as selftest_main, run_self_test
from app.llm.testing import FlakyLLM
from app.main import create_app
from tests.llm_helpers import KEY, Server


class CountingFake(FakeLLM):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.health_calls = 0

    def health(self):
        self.health_calls += 1
        return super().health()


def make_client(llm, settings=None):
    settings = settings or Settings(_env_file=None)
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[llm_dependency] = lambda: llm
    return TestClient(app), app


def test_model_health_success_has_no_secrets():
    client, _ = make_client(FakeLLM())
    resp = client.get("/model/health")
    assert resp.status_code == 200
    body = resp.json()
    assert (body["provider"], body["model"], body["reachable"]) == ("fake", "fake", True)
    assert set(body) == {"provider", "model", "reachable", "message", "checked_at", "usage"}


def test_model_health_is_cached_for_30_seconds():
    now = [0.0]
    fake = CountingFake()
    client, app = make_client(fake)
    app.state.model_health_cache = HealthCache(clock=lambda: now[0])
    client.get("/model/health")
    now[0] = 29
    client.get("/model/health")
    assert fake.health_calls == 1
    now[0] = 31
    client.get("/model/health")
    assert fake.health_calls == 2


def test_model_health_503_with_readable_message_when_unreachable():
    class Down(FakeLLM):
        def health(self):
            raise ProviderUnreachable(f"groq could not be reached. key {KEY}", "groq")

    client, _ = make_client(Down())
    resp = client.get("/model/health")
    assert resp.status_code == 503
    body = resp.json()
    assert body["reachable"] is False and "could not be reached" in body["message"]
    assert KEY not in resp.text


def test_failures_are_not_cached():
    llm = FlakyLLM(FakeLLM(), fail_times=0)
    state = {"down": True}

    class Toggle(FakeLLM):
        def health(self):
            if state["down"]:
                raise ProviderUnreachable("down")
            return super().health()

    client, _ = make_client(Toggle())
    assert client.get("/model/health").status_code == 503
    state["down"] = False
    assert client.get("/model/health").status_code == 200
    assert llm.calls == 0


def test_model_health_503_when_the_model_name_is_wrong():
    class NoModel(FakeLLM):
        def health(self):
            return ProviderHealth("groq", "nope", True, False, "groq is reachable but model 'nope' is not in its list")

    resp = make_client(NoModel())[0].get("/model/health")
    assert resp.status_code == 503 and resp.json()["reachable"] is True and "nope" in resp.json()["message"]


def test_model_health_503_when_the_factory_itself_fails():
    settings = Settings(_env_file=None, llm_provider="groq", llm_model="m")          # no key set
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    resp = TestClient(app).get("/model/health")
    assert resp.status_code == 503 and "GROQ_API_KEY" in resp.json()["message"]
    assert resp.json()["provider"] == "groq"


def test_model_health_with_a_real_client_over_a_mocked_transport():
    server = Server(models=["llama-x"])
    llm = OpenAICompatClient(provider="groq", model="llama-x", api_key=KEY, temperature=0.2, timeout_s=5, http=server.http())
    resp = make_client(llm)[0].get("/model/health")
    assert resp.status_code == 200 and resp.json()["provider"] == "groq"
    assert KEY not in resp.text
    assert server.requests[0].url.path == "/openai/v1/models"


def test_model_health_401_from_the_provider_is_a_readable_503():
    server = Server(httpx.Response(401, json={"error": {"message": "Invalid API Key"}}))
    llm = OpenAICompatClient(provider="groq", model="m", api_key=KEY, temperature=0.2, timeout_s=5, http=server.http())
    resp = make_client(llm)[0].get("/model/health")
    assert resp.status_code == 503 and "GROQ_API_KEY" in resp.json()["message"] and KEY not in resp.text


def test_health_route_still_works(client):
    assert client.get("/health").status_code == 200


# --- selftest (FakeLLM only; the real call is run by hand) -------------------------------------------------------

def test_run_self_test_with_a_fake_model():
    reply, meta = run_self_test(FakeLLM([{"status": "ok", "note": "I am working."}]))
    assert reply.status == "ok" and meta.provider == "fake"


def test_selftest_main_with_the_fake_provider_fails_readably_without_a_script(monkeypatch, capsys):
    monkeypatch.setattr("app.llm.selftest.get_settings", lambda: Settings(_env_file=None))
    with pytest.raises(AssertionError, match="no scripted response"):
        selftest_main([])                                 # FakeLLM has nothing scripted: it refuses, never invents


def test_selftest_main_prints_a_readable_error_and_no_key(monkeypatch, capsys):
    settings = Settings(_env_file=None, llm_provider="groq", llm_model="m", groq_api_key=SecretStr(KEY))
    monkeypatch.setattr("app.llm.selftest.get_settings", lambda: settings)
    monkeypatch.setattr("app.llm.selftest.get_llm", lambda s, **kw: _raising())
    assert selftest_main([]) == 1
    out = capsys.readouterr().out
    assert "FAILED (ModelNotFound)" in out and KEY not in out


def _raising():
    class Bad(FakeLLM):
        def complete_json_with_meta(self, *a, **k):
            raise ModelNotFound("Model 'x' is not available at groq.", "groq")

    return Bad()
