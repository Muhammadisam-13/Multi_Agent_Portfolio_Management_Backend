"""One-time setup of the private `evidence` schema on the shared Supabase Postgres (decision D23).

Run it once, by the person who owns the Supabase project:

    $env:MIZAN_ADMIN_DATABASE_URL = "<Session pooler URL, port 5432, sslmode=require>"
    venv\\Scripts\\python.exe scripts\\setup_supabase_evidence.py --dry-run     # prints the SQL only, no connection
    venv\\Scripts\\python.exe scripts\\setup_supabase_evidence.py

What it does, in ONE transaction and safe to run again:
  * creates the schema `evidence` (nothing in `public` and no table of the Flutter app is touched);
  * creates the roles `mizan_writer` and `mizan_reader` if they are missing, with random passwords; an existing role's password is changed only
    with --rotate;
  * revokes everything on `evidence` from public, anon, authenticated and service_role (the roles the Supabase Data API uses);
  * gives mizan_writer usage + create and mizan_reader usage, and sets default privileges so tables mizan_writer creates can be read by mizan_reader.
Then it checks that `evidence` is not exposed through the Data API, and appends MIZAN_DATABASE_URL (the writer URL) to .env.

Settings come from environment variables; a name that is not set is read from the .env file in the current folder (run it from the backend folder).
Secrets: URLs and passwords are read from there or generated, never printed, except the reader URL, which is printed once for you to
share privately. Nothing here is logged.
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

SCHEMA = "evidence"
WRITER = "mizan_writer"
READER = "mizan_reader"
DATA_API_ROLES = ("anon", "authenticated", "service_role")  # the roles the Supabase Data API (PostgREST) uses
ADMIN_ENV = "MIZAN_ADMIN_DATABASE_URL"
TARGET_ENV = "MIZAN_DATABASE_URL"
HIDDEN = "'<password hidden>'"


class SetupError(Exception):
    """A readable message that never contains a URL or a password."""


# ---------------------------------------------------------------- URLs (pure, no network)

def normalize_admin_url(url: str) -> str:
    """Make the admin URL usable by psycopg: plain `postgresql://` scheme, sslmode=require. Refuses the transaction pooler."""
    url = (url or "").strip()
    if not url:
        raise SetupError(f"{ADMIN_ENV} is not set, neither in the environment nor in the .env file (use the Session pooler URL, port 5432).")
    parts = urlsplit(url)
    scheme = parts.scheme.split("+")[0]
    if scheme not in ("postgres", "postgresql") or not parts.hostname or not parts.username:
        raise SetupError(f"{ADMIN_ENV} is not a postgresql:// URL with a user and a host.")
    if parts.port == 6543:
        raise SetupError("Port 6543 is the Transaction pooler. Use the Session pooler URL (port 5432): the setup runs DDL in a transaction.")
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.setdefault("sslmode", "require")
    return urlunsplit(("postgresql", parts.netloc, parts.path, urlencode(query), ""))


def pooler_suffix(admin_user: str) -> str:
    """`postgres.PROJECTREF` -> `.PROJECTREF` (the Supabase pooler wants the project ref after the role name); `postgres` -> ''."""
    return "." + admin_user.split(".", 1)[1] if "." in admin_user else ""


def build_role_url(admin_url: str, role: str, password: str) -> str:
    """Same host, port and database as the admin URL, with the role (plus the pooler suffix) and its password."""
    parts = urlsplit(normalize_admin_url(admin_url))
    suffix = pooler_suffix(parts.username or "")
    host = parts.hostname or ""
    netloc = f"{quote(role + suffix, safe='.')}:{quote(password, safe='')}@{host}" + (f":{parts.port}" if parts.port else "")
    return urlunsplit(("postgresql", netloc, parts.path, parts.query, ""))


def new_password() -> str:
    return secrets.token_urlsafe(32)  # only [A-Za-z0-9_-]: safe inside a SQL literal and a URL


# ---------------------------------------------------------------- SQL (pure, no network)

def build_statements(existing_roles: set[str], rotate: bool, passwords: dict[str, str]) -> list[str]:
    """The SQL of the setup, in order. `passwords` holds a fresh password for each role (used only where a role is created or rotated)."""
    stmts: list[str] = [f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"]
    for role in (WRITER, READER):
        if role not in existing_roles:
            stmts.append(f"CREATE ROLE {role} LOGIN PASSWORD '{passwords[role]}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS")
        elif rotate:
            stmts.append(f"ALTER ROLE {role} WITH LOGIN PASSWORD '{passwords[role]}'")
    roles_sql = ", ".join(f"'{r}'" for r in DATA_API_ROLES)
    stmts += [
        # the current (admin) user must be a member of mizan_writer to set default privileges on its behalf
        f"GRANT {WRITER} TO CURRENT_USER",
        f"REVOKE ALL ON SCHEMA {SCHEMA} FROM PUBLIC",
        f"""DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY[{roles_sql}] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('REVOKE ALL ON SCHEMA {SCHEMA} FROM %I', r);
      EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA {SCHEMA} FROM %I', r);
      EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA {SCHEMA} FROM %I', r);
      EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {SCHEMA} FROM %I', r);
      EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE {WRITER} IN SCHEMA {SCHEMA} REVOKE ALL ON TABLES FROM %I', r);
    END IF;
  END LOOP;
END $$""",
        f"GRANT USAGE, CREATE ON SCHEMA {SCHEMA} TO {WRITER}",
        f"GRANT USAGE ON SCHEMA {SCHEMA} TO {READER}",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA {SCHEMA} TO {READER}",
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {WRITER} IN SCHEMA {SCHEMA} GRANT SELECT ON TABLES TO {READER}",
    ]
    return stmts


def mask_passwords(stmt: str, passwords: dict[str, str]) -> str:
    for pw in passwords.values():
        stmt = stmt.replace(f"'{pw}'", HIDDEN)
    return stmt


# ---------------------------------------------------------------- .env (the script reads it; nobody prints it)

def set_env_value(env_path: Path, name: str, value: str) -> str:
    """Set NAME=value in the .env file: replace the line if there is one, else append. Returns 'replaced' or 'appended'."""
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    out, found = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == name and not line.lstrip().startswith("#"):
            out.append(f"{name}={value}")
            found = True
        else:
            out.append(line)
    if not found:
        out.append(f"{name}={value}")
    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return "replaced" if found else "appended"


def read_env_file(env_path: Path, names: tuple[str, ...]) -> dict[str, str]:
    """Values of the given names from a .env file (NAME=value lines; optional quotes; comments and other names ignored). Never printed."""
    found: dict[str, str] = {}
    if not env_path.exists():
        return found
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if name in names and value:
            found[name] = value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'" else value
    return found


def setting(name: str, env_file_values: dict[str, str]) -> str:
    """A real environment variable wins; otherwise the value from the .env file; otherwise ''."""
    return os.environ.get(name) or env_file_values.get(name, "")


# ---------------------------------------------------------------- Data API checks

def schema_exposed(db_schemas_setting: str | None, schema: str = SCHEMA) -> bool | None:
    """True/False from the value of pgrst.db_schemas ('public,graphql_public'); None when it could not be read."""
    if db_schemas_setting is None:
        return None
    return schema in [s.strip() for s in db_schemas_setting.split(",")]


def rest_refused(status: int) -> bool:
    """A REST request for the evidence schema must NOT succeed (PostgREST answers 406 'Invalid schema'; 401/403 also count as refused)."""
    return status >= 400


def check_data_api_exposure(cur) -> bool | None:
    cur.execute(
        "SELECT cfg FROM pg_db_role_setting s JOIN pg_roles r ON r.oid = s.setrole, unnest(s.setconfig) cfg "
        "WHERE r.rolname = 'authenticator' AND cfg LIKE 'pgrst.db_schemas=%'"
    )
    row = cur.fetchone()
    return schema_exposed(row[0].split("=", 1)[1] if row else None)


def check_rest_request(base_url: str, key: str) -> int | None:
    req = urllib.request.Request(base_url.rstrip("/") + "/rest/v1/", headers={"apikey": key, "Accept-Profile": SCHEMA})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - the project's own https URL
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


# ---------------------------------------------------------------- run

def run(args: argparse.Namespace) -> int:
    passwords = {WRITER: new_password(), READER: new_password()}

    if args.dry_run:
        print("DRY RUN: no connection is made. Assuming neither role exists yet; a real run skips roles that already exist.")
        for s in build_statements(set(), args.rotate, passwords):
            print(mask_passwords(s, passwords) + ";\n")
        return 0

    file_values = read_env_file(Path(args.env_file), (ADMIN_ENV, "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY"))
    admin_url = normalize_admin_url(setting(ADMIN_ENV, file_values))
    try:
        import psycopg
    except ImportError as e:  # pragma: no cover
        raise SetupError("psycopg is not installed: pip install -r requirements.txt") from e

    try:
        with psycopg.connect(admin_url, autocommit=False, connect_timeout=20) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT rolname FROM pg_roles WHERE rolname IN (%s, %s)", (WRITER, READER))
                existing = {r[0] for r in cur.fetchall()}
                stmts = build_statements(existing, args.rotate, passwords)
                for s in stmts:
                    cur.execute(s)
                exposed = check_data_api_exposure(cur)
            conn.commit()  # the whole setup is one transaction
    except psycopg.Error as e:
        # psycopg error text can echo parts of the connection; print only the class and the SQLSTATE
        raise SetupError(f"database error ({type(e).__name__}, sqlstate {getattr(e, 'sqlstate', None)}). Nothing was committed.") from None

    print(f"schema {SCHEMA}: ready. Roles already there before this run: {sorted(existing) or 'none'}.")

    if exposed is True:
        print(f"WARNING: `{SCHEMA}` IS listed in the Data API's exposed schemas (pgrst.db_schemas). Remove it in Supabase: Settings > Data API > Exposed schemas.")
    elif exposed is False:
        print(f"check (a): `{SCHEMA}` is not in the Data API's exposed schemas.")
    else:
        print("check (a): could not read the Data API's exposed schemas; look at Supabase: Settings > Data API > Exposed schemas.")

    base, key = setting("SUPABASE_URL", file_values), setting("SUPABASE_PUBLISHABLE_KEY", file_values)
    if base and key:
        status = check_rest_request(base, key)
        if status is None:
            print("check (b): the REST request could not be made.")
        else:
            print(f"check (b): REST request for schema {SCHEMA} with the publishable key -> HTTP {status}: "
                  + ("refused, good." if rest_refused(status) else "NOT refused: the schema may be exposed!"))
    else:
        print("check (b) skipped: SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY are not both set.")

    new_roles = {r for r in (WRITER, READER) if r not in existing or args.rotate}
    env_path = Path(args.env_file)
    if WRITER in new_roles:
        how = set_env_value(env_path, TARGET_ENV, build_role_url(admin_url, WRITER, passwords[WRITER]))
        print(f"{TARGET_ENV} ({how}) in {env_path.name}.")
    else:
        print(f"{WRITER} already existed and its password was not changed, so {TARGET_ENV} was not written (use --rotate for a new password).")
    if READER in new_roles:
        print("Reader URL for teammates (read-only; share it privately, it is printed only now):")
        print(build_role_url(admin_url, READER, passwords[READER]))
    else:
        print(f"{READER} already existed and its password was not changed (use --rotate for a new one).")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--dry-run", action="store_true", help="print the SQL (passwords hidden) and exit; no connection")
    p.add_argument("--rotate", action="store_true", help="set new passwords for roles that already exist")
    p.add_argument("--env-file", default=".env", help="where MIZAN_DATABASE_URL is written (default: .env in the current folder)")
    try:
        return run(p.parse_args(argv))
    except SetupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
