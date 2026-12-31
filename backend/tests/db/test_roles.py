"""What runway_app and runway_owner may do, and the bootstrap script that creates them."""

import os
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest
from psycopg import errors
from sqlalchemy import Engine, make_url, text
from sqlalchemy.exc import DBAPIError

from finance.settings import Settings

pytestmark = pytest.mark.db

APP_ROLE = "runway_app"
OWNER_ROLE = "runway_owner"

TABLE_PRIVILEGES = (
    "SELECT",
    "INSERT",
    "UPDATE",
    "DELETE",
    "TRUNCATE",
    "REFERENCES",
    "TRIGGER",
    "MAINTAIN",
)

# Everything runway_app may do to each table in public. A table missing here fails
# test_app_grants_match_the_expected_map, so each new table has to be decided on.
EXPECTED_APP_GRANTS: dict[str, frozenset[str]] = {
    # No UPDATE yet: nothing changes an account after it is created.
    "accounts": frozenset({"SELECT", "INSERT"}),
    # The app never reads Alembic's bookkeeping.
    "alembic_version": frozenset(),
    # Insert-only: an event is never changed or removed.
    "audit_events": frozenset({"SELECT", "INSERT"}),
    # Insert-only: ledger rows are never changed or removed.
    "entries": frozenset({"SELECT", "INSERT"}),
    # UPDATE fills in the response after the key is claimed. Keys are kept for good.
    "idempotency_keys": frozenset({"SELECT", "INSERT", "UPDATE"}),
    # DELETE because sessions expire.
    "sessions": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
    # No UPDATE yet: nothing changes a transaction after it is created.
    "transactions": frozenset({"SELECT", "INSERT"}),
    # There is one user, and it is never removed.
    "users": frozenset({"SELECT", "INSERT", "UPDATE"}),
}


def assert_denied(engine: Engine, statement: str) -> None:
    """The statement fails for lack of privilege. Its transaction is rolled back either way."""
    with engine.connect() as connection, pytest.raises(DBAPIError) as caught:
        connection.execute(text(statement))
    error = caught.value.orig
    assert isinstance(error, errors.InsufficientPrivilege), type(error).__name__


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_events SET reason = 'x'", "DELETE FROM audit_events", "TRUNCATE audit_events"],
)
def test_app_role_cannot_change_audit_events(app_engine: Engine, statement: str) -> None:
    assert_denied(app_engine, statement)


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE public.intruder (id int)",
        "CREATE TEMP TABLE intruder (id int)",
        "CREATE SCHEMA intruder",
        "ALTER TABLE alembic_version ADD COLUMN intruder int",
        "DROP TABLE alembic_version",
    ],
)
def test_app_role_cannot_change_the_schema(app_engine: Engine, statement: str) -> None:
    assert_denied(app_engine, statement)


def test_app_role_cannot_become_the_owner(app_engine: Engine) -> None:
    assert_denied(app_engine, f"SET ROLE {OWNER_ROLE}")


def test_app_grants_match_the_expected_map(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        tables = connection.execute(
            text(
                "SELECT c.relname FROM pg_class c"
                " JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')"
            )
        ).scalars()
        actual: dict[str, set[str]] = {str(table): set() for table in tables}
        granted = connection.execute(
            text(
                "SELECT c.relname, p.privilege FROM pg_class c"
                " JOIN pg_namespace n ON n.oid = c.relnamespace"
                " CROSS JOIN unnest(CAST(:privileges AS text[])) AS p(privilege)"
                " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')"
                " AND has_table_privilege(:role, c.oid, p.privilege)"
            ),
            {"privileges": list(TABLE_PRIVILEGES), "role": APP_ROLE},
        )
        for table, privilege in granted:
            actual[str(table)].add(str(privilege))
    assert {table: frozenset(privileges) for table, privileges in actual.items()} == (
        EXPECTED_APP_GRANTS
    )


def test_no_column_level_grants(owner_engine: Engine) -> None:
    # has_table_privilege misses these, so GRANT UPDATE (col) would slip past the map above.
    with owner_engine.connect() as connection:
        columns = connection.execute(
            text(
                "SELECT c.relname, a.attname FROM pg_attribute a"
                " JOIN pg_class c ON c.oid = a.attrelid"
                " JOIN pg_namespace n ON n.oid = c.relnamespace"
                " WHERE n.nspname = 'public' AND a.attacl IS NOT NULL"
            )
        )
        granted = [f"{table}.{column}" for table, column in columns]
    assert granted == [], f"Column-level grants found on: {', '.join(granted)}"


@pytest.mark.parametrize("role", [APP_ROLE, OWNER_ROLE])
def test_role_has_no_special_powers(owner_engine: Engine, role: str) -> None:
    with owner_engine.connect() as connection:
        powers = connection.execute(
            text(
                "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls"
                " FROM pg_roles WHERE rolname = :role"
            ),
            {"role": role},
        ).one()
    assert tuple(powers) == (False, False, False, False, False)


def test_app_role_owns_nothing(owner_engine: Engine) -> None:
    # pg_shdepend records the owner of every object in every database.
    with owner_engine.connect() as connection:
        owned = connection.execute(
            text(
                "SELECT count(*) FROM pg_shdepend"
                " WHERE refclassid = 'pg_authid'::regclass"
                " AND refobjid = CAST(:role AS regrole) AND deptype = 'o'"
            ),
            {"role": APP_ROLE},
        ).scalar_one()
    assert owned == 0


def test_owner_role_owns_the_database_schema_and_tables(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        database_owner = connection.execute(
            text("SELECT datdba::regrole::text FROM pg_database WHERE datname = current_database()")
        ).scalar_one()
        # PostgreSQL 15 and later give public to pg_database_owner unless it's changed.
        schema_owner = connection.execute(
            text("SELECT nspowner::regrole::text FROM pg_namespace WHERE nspname = 'public'")
        ).scalar_one()
        table_owners = set(
            connection.execute(
                text(
                    "SELECT DISTINCT c.relowner::regrole::text FROM pg_class c"
                    " JOIN pg_namespace n ON n.oid = c.relnamespace"
                    " WHERE n.nspname = 'public'"
                )
            ).scalars()
        )
    assert database_owner == OWNER_ROLE
    assert schema_owner == OWNER_ROLE
    assert table_owners == {OWNER_ROLE}


def test_role_without_grants_cannot_connect(admin_engine: Engine) -> None:
    probe, password = "runway_probe", "probe-only-password"
    with admin_engine.begin() as connection:
        connection.execute(text(f"DROP ROLE IF EXISTS {probe}"))
        connection.execute(text(f"CREATE ROLE {probe} LOGIN PASSWORD '{password}'"))
    try:
        url = admin_engine.url
        with pytest.raises(psycopg.OperationalError, match="permission denied for database"):
            psycopg.connect(
                host=url.host,
                port=url.port,
                user=probe,
                password=password,
                dbname=url.database,
            ).close()
    finally:
        with admin_engine.begin() as connection:
            connection.execute(text(f"DROP ROLE {probe}"))


# The bootstrap script


def run_bootstrap(
    backend_dir: Path, settings: Settings, **overrides: str
) -> subprocess.CompletedProcess[str]:
    """Run db_roles.py with the test settings, each URL replaceable by keyword."""
    env = {
        **os.environ,
        "DATABASE_URL": str(settings.database_url),
        "MIGRATION_DATABASE_URL": str(settings.migration_database_url),
        "DATABASE_ADMIN_URL": str(settings.database_admin_url),
        **overrides,
    }
    return subprocess.run(
        [sys.executable, "scripts/db_roles.py"],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def role_and_grant_state(engine: Engine) -> list[tuple[object, ...]]:
    # Passwords are left out: SCRAM salts each one afresh, and the owner can't read them.
    queries = [
        (
            "SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin,"
            " rolreplication, rolbypassrls, rolconnlimit, rolvaliduntil, rolconfig"
            " FROM pg_roles WHERE rolname IN ('runway_app', 'runway_owner') ORDER BY rolname"
        ),
        (
            "SELECT datname, datdba::regrole::text, datacl::text"
            " FROM pg_database WHERE datname = current_database()"
        ),
        "SELECT nspowner::regrole::text, nspacl::text FROM pg_namespace WHERE nspname = 'public'",
        (
            "SELECT roleid::regrole::text, member::regrole::text FROM pg_auth_members"
            " WHERE roleid::regrole::text IN ('runway_app', 'runway_owner')"
            " OR member::regrole::text IN ('runway_app', 'runway_owner')"
            " ORDER BY 1, 2"
        ),
        (
            "SELECT c.relname, c.relowner::regrole::text, c.relacl::text FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' ORDER BY c.relname"
        ),
    ]
    with engine.connect() as connection:
        return [tuple(row) for query in queries for row in connection.execute(text(query))]


def test_bootstrap_twice_changes_nothing(
    backend_dir: Path, db_settings: Settings, owner_engine: Engine
) -> None:
    before = role_and_grant_state(owner_engine)
    for _ in range(2):
        result = run_bootstrap(backend_dir, db_settings)
        assert result.returncode == 0, result.stderr
        assert role_and_grant_state(owner_engine) == before


def test_bootstrap_sets_passwords_without_printing_them(
    backend_dir: Path, db_settings: Settings
) -> None:
    # The quote catches a password formatted into SQL, and @ and % catch one that isn't
    # URL-decoded. Encoding changes those characters, so the output check looks for each
    # password's alphanumeric start, which appears in the raw and the encoded form alike.
    passwords = {APP_ROLE: "Qz7app'Pw@%4815", OWNER_ROLE: "Kx9owner'Pw@%1623"}
    markers = ("Qz7app", "Kx9owner")
    app_url = make_url(str(db_settings.database_url)).set(password=passwords[APP_ROLE])
    owner_url = make_url(str(db_settings.migration_database_url)).set(
        password=passwords[OWNER_ROLE]
    )
    try:
        result = run_bootstrap(
            backend_dir,
            db_settings,
            DATABASE_URL=app_url.render_as_string(hide_password=False),
            MIGRATION_DATABASE_URL=owner_url.render_as_string(hide_password=False),
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout
        for marker in markers:
            assert marker not in result.stdout + result.stderr
        for role, password in passwords.items():
            with psycopg.connect(
                host=app_url.host,
                port=app_url.port,
                dbname=app_url.database,
                user=role,
                password=password,
            ) as connection:
                assert connection.execute("SELECT 1").fetchone() == (1,)
    finally:
        # Put the real passwords back for the rest of the run.
        restored = run_bootstrap(backend_dir, db_settings)
        assert restored.returncode == 0, restored.stderr


def test_bootstrap_failure_never_prints_passwords(backend_dir: Path, db_settings: Settings) -> None:
    admin_password, app_password = "Adm1nPw2718", "Qz7appPw4815"
    admin_url = make_url(str(db_settings.database_admin_url)).set(password=admin_password, port=1)
    app_url = make_url(str(db_settings.database_url)).set(password=app_password)
    result = run_bootstrap(
        backend_dir,
        db_settings,
        DATABASE_ADMIN_URL=admin_url.render_as_string(hide_password=False),
        DATABASE_URL=app_url.render_as_string(hide_password=False),
    )
    assert result.returncode != 0
    for password in (admin_password, app_password):
        assert password not in result.stdout + result.stderr
