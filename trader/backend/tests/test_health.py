import socket

import pytest
from fastapi.testclient import TestClient

from app import __version__
from app.core.config import Settings, get_settings
from app.main import create_app


def test_health_reports_status_version_provider_and_fetch_mode(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__, "llm_provider": "fake", "live_fetch": False,
                           "snapshot_name": resp.json()["snapshot_name"], "as_of": resp.json()["as_of"]}


def test_health_reflects_settings():
    settings = Settings(_env_file=None, llm_provider="groq", live_fetch=True)
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    body = TestClient(app).get("/health").json()
    assert body["llm_provider"] == "groq"
    assert body["live_fetch"] is True


@pytest.mark.parametrize("origin", ["http://localhost:3000", "http://127.0.0.1:3000"])
def test_cors_allows_local_frontend(client, origin):
    resp = client.options("/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
    assert resp.status_code == 200
    assert resp.headers["access-control-allow-origin"] == origin


def test_cors_rejects_other_origins(client):
    resp = client.options("/health", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in resp.headers


def test_network_is_blocked_in_tests():
    with pytest.raises(RuntimeError, match="network access is not allowed"):
        socket.create_connection(("93.184.216.34", 80), timeout=1)
