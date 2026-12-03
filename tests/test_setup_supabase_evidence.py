"""The setup script's pure parts: URL building, SQL generation, the .env writer. No network and no database (never run the script itself here)."""
import importlib.util
import socket
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "setup_supabase_evidence.py"
spec = importlib.util.spec_from_file_location("setup_supabase_evidence", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

ADMIN = "postgres://postgres.abcdefgh:adminpw@aws-0-eu.pooler.supabase.com:5432/postgres"
PW = {mod.WRITER: "W" * 43, mod.READER: "R" * 43}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("these tests must not open a connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)


def test_admin_url_is_normalized_and_gets_sslmode():
    out = mod.normalize_admin_url(ADMIN)
    assert out.startswith("postgresql://postgres.abcdefgh:adminpw@aws-0-eu.pooler.supabase.com:5432/postgres")
    assert "sslmode=require" in out


def test_admin_url_keeps_an_existing_sslmode_and_drops_driver_suffix():
    out = mod.normalize_admin_url("postgresql+psycopg://u.p:x@h:5432/postgres?sslmode=verify-full")
    assert out.startswith("postgresql://") and "sslmode=verify-full" in out and out.count("sslmode") == 1


@pytest.mark.parametrize("bad", ["", "mysql://u:p@h:5432/db", "postgresql://h:5432/db", "not a url"])
def test_bad_admin_urls_are_refused_without_echoing_them(bad):
    with pytest.raises(mod.SetupError) as e:
        mod.normalize_admin_url(bad)
    assert bad == "" or bad not in str(e.value)


def test_transaction_pooler_port_is_refused():
    with pytest.raises(mod.SetupError, match="Transaction pooler"):
        mod.normalize_admin_url("postgresql://u.p:x@h:6543/postgres")


def test_role_url_keeps_host_port_db_and_adds_the_project_suffix():
    url = mod.build_role_url(ADMIN, mod.WRITER, "pa/ss word")
    assert url.startswith("postgresql://mizan_writer.abcdefgh:pa%2Fss%20word@aws-0-eu.pooler.supabase.com:5432/postgres")
    assert "sslmode=require" in url and "adminpw" not in url


def test_role_url_without_a_suffix_when_the_admin_user_has_none():
    url = mod.build_role_url("postgresql://postgres:x@db.example.com:5432/postgres", mod.READER, "pw")
    assert url.startswith("postgresql://mizan_reader:pw@db.example.com:5432/postgres")


def test_passwords_are_random_and_url_safe():
    a, b = mod.new_password(), mod.new_password()
    assert a != b and len(a) >= 40 and all(c.isalnum() or c in "-_" for c in a)


def sql(existing=frozenset(), rotate=False):
    return "\n".join(mod.build_statements(set(existing), rotate, PW))


def test_sql_creates_schema_and_roles_on_a_fresh_database():
    s = sql()
    assert "CREATE SCHEMA IF NOT EXISTS evidence" in s
    assert "CREATE ROLE mizan_writer LOGIN PASSWORD" in s and "CREATE ROLE mizan_reader LOGIN PASSWORD" in s


def test_sql_never_changes_an_existing_roles_password_without_rotate():
    s = sql(existing={mod.WRITER, mod.READER})
    assert "PASSWORD" not in s and "CREATE ROLE" not in s


def test_sql_rotate_changes_passwords_of_existing_roles_only():
    s = sql(existing={mod.WRITER}, rotate=True)
    assert "ALTER ROLE mizan_writer WITH LOGIN PASSWORD" in s and "CREATE ROLE mizan_reader" in s and "ALTER ROLE mizan_reader" not in s


def test_sql_locks_the_schema_down_and_sets_default_privileges():
    s = sql()
    assert "REVOKE ALL ON SCHEMA evidence FROM PUBLIC" in s
    assert "'anon', 'authenticated', 'service_role'" in s and "REVOKE ALL ON SCHEMA evidence FROM %I" in s
    assert "GRANT USAGE, CREATE ON SCHEMA evidence TO mizan_writer" in s
    assert "GRANT USAGE ON SCHEMA evidence TO mizan_reader" in s
    assert "ALTER DEFAULT PRIVILEGES FOR ROLE mizan_writer IN SCHEMA evidence GRANT SELECT ON TABLES TO mizan_reader" in s


def test_sql_never_touches_schema_public():
    low = sql().lower()
    assert "schema public" not in low and "public." not in low and "in schema public" not in low


def test_masking_hides_every_password():
    masked = "\n".join(mod.mask_passwords(x, PW) for x in mod.build_statements(set(), False, PW))
    assert "W" * 43 not in masked and "R" * 43 not in masked and masked.count("<password hidden>") == 2


def test_env_writer_appends_then_replaces_without_duplicates(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\n# MIZAN_DATABASE_URL=old comment\nMIZAN_SNAPSHOT=demo-v3\n", encoding="utf-8")
    assert mod.set_env_value(env, "MIZAN_DATABASE_URL", "postgresql://x") == "appended"
    assert mod.set_env_value(env, "MIZAN_DATABASE_URL", "postgresql://y") == "replaced"
    text = env.read_text(encoding="utf-8")
    assert text.count("\nMIZAN_DATABASE_URL=") == 1 and "MIZAN_DATABASE_URL=postgresql://y" in text
    assert "A=1" in text and "MIZAN_SNAPSHOT=demo-v3" in text and "# MIZAN_DATABASE_URL=old comment" in text


def test_env_writer_creates_a_missing_file(tmp_path):
    env = tmp_path / "new.env"
    assert mod.set_env_value(env, "X", "1") == "appended" and env.read_text(encoding="utf-8") == "X=1\n"


def test_data_api_exposure_parsing():
    assert mod.schema_exposed("public, graphql_public") is False
    assert mod.schema_exposed("public,evidence") is True
    assert mod.schema_exposed(None) is None


def test_rest_refusal_rule():
    assert mod.rest_refused(406) and mod.rest_refused(401) and not mod.rest_refused(200)


def test_dry_run_prints_masked_sql_and_makes_no_connection(capsys):
    assert mod.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "CREATE SCHEMA IF NOT EXISTS evidence" in out and "<password hidden>" in out


def test_env_file_reader_takes_only_wanted_names_and_strips_quotes(tmp_path):
    env = tmp_path / ".env"
    lines = ["# c", 'MIZAN_ADMIN_DATABASE_URL="postgresql://a"', "OTHER=1", "SUPABASE_URL=", "SUPABASE_PUBLISHABLE_KEY='k'"]
    env.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
    got = mod.read_env_file(env, (mod.ADMIN_ENV, "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY"))
    assert got == {mod.ADMIN_ENV: "postgresql://a", "SUPABASE_PUBLISHABLE_KEY": "k"}
    assert mod.read_env_file(tmp_path / "missing.env", (mod.ADMIN_ENV,)) == {}


def test_real_environment_wins_over_the_env_file(monkeypatch):
    monkeypatch.delenv("X_SETTING", raising=False)
    assert mod.setting("X_SETTING", {"X_SETTING": "from-file"}) == "from-file"
    monkeypatch.setenv("X_SETTING", "from-env")
    assert mod.setting("X_SETTING", {"X_SETTING": "from-file"}) == "from-env"
    assert mod.setting("NOT_SET_ANYWHERE_X", {}) == ""
