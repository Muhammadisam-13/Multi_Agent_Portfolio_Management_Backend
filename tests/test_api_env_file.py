"""The API reads MIZAN_EVIDENCE_SOURCE and MIZAN_DATABASE_URL from .env when the environment does not have them."""
import pytest

import api.config
from api.config import Settings

NAMES = ("MIZAN_EVIDENCE_SOURCE", "MIZAN_DATABASE_URL", "MIZAN_SNAPSHOT")


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / ".env"
    monkeypatch.setattr(api.config, "ENV_FILE", path)
    return path


def test_values_come_from_the_env_file(env_file):
    env_file.write_text('# comment\nMIZAN_EVIDENCE_SOURCE=database\nMIZAN_DATABASE_URL="postgresql://r:pw@h/db?sslmode=require"\n',
                        encoding="utf-8-sig")
    s = Settings.from_env()
    assert s.evidence_source == "database" and s.database_url == "postgresql://r:pw@h/db?sslmode=require"


def test_a_real_environment_variable_wins(env_file, monkeypatch):
    env_file.write_text("MIZAN_EVIDENCE_SOURCE=database\nMIZAN_DATABASE_URL=postgresql://from-file\n", encoding="utf-8")
    monkeypatch.setenv("MIZAN_EVIDENCE_SOURCE", "files")
    monkeypatch.setenv("MIZAN_DATABASE_URL", "postgresql://from-environment")
    s = Settings.from_env()
    assert s.evidence_source == "files" and s.database_url == "postgresql://from-environment"


def test_only_those_two_names_are_read_and_a_missing_file_is_fine(env_file):
    assert Settings.from_env().evidence_source == "files"
    env_file.write_text("MIZAN_SNAPSHOT=other\nMIZAN_WRITER_DATABASE_URL=postgresql://writer\n", encoding="utf-8")
    s = Settings.from_env()
    assert s.snapshot == "demo-v3" and s.database_url == ""


def test_the_url_is_not_in_the_settings_repr(env_file):
    env_file.write_text("MIZAN_DATABASE_URL=postgresql://r:topsecret@h/db\n", encoding="utf-8")
    assert "topsecret" not in repr(Settings.from_env())
