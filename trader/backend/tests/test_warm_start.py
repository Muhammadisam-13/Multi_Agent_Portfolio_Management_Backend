"""The Mizan evidence store is loaded when the app starts (not on the first request); an unreachable source does not stop the start."""

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from tests.mizan_bridge_helpers import bsettings, write_mizan_snapshot


def start(settings):
    app = create_app(settings)
    app.dependency_overrides[get_settings] = lambda: settings
    return app


def test_the_store_is_loaded_at_startup(tmp_path):
    folder = write_mizan_snapshot(tmp_path / "snaps")
    app = start(bsettings(tmp_path, folder.parent))
    with TestClient(app):
        assert app.state.evidence_cache["store"].snapshot_name == "mizan:bridge-test"


def test_a_missing_source_is_logged_and_the_app_still_starts(tmp_path, caplog):
    app = start(bsettings(tmp_path, tmp_path / "empty"))
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200 and not app.state.evidence_cache.get("store")
    assert "evidence store not warmed" in caplog.text
