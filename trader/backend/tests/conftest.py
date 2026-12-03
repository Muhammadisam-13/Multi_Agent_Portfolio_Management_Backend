"""Shared fixtures. Tests never read backend/.env, never use real keys and never reach the network."""

import socket

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _guard(address) -> None:
    host = address[0] if isinstance(address, tuple) else address
    # loopback stays allowed: on Windows the asyncio event loop talks to itself through a local socket pair
    if host not in _LOOPBACK:
        raise RuntimeError(f"network access is not allowed in tests (tried to connect to {address!r})")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def connect(self, address):
        _guard(address)
        return _real_connect(self, address)

    def connect_ex(self, address):
        _guard(address)
        return _real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Remove any settings variables from the shell so they cannot leak into a test."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)


@pytest.fixture
def client(settings) -> TestClient:
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)
