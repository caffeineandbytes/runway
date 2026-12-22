"""Create runway_owner and runway_app, and the database they use. Safe to run again.

Connects as the superuser in DATABASE_ADMIN_URL. Each role's password comes from its
own URL: DATABASE_URL for runway_app, MIGRATION_DATABASE_URL for runway_owner. The
database is the one named in DATABASE_URL.

It never takes over tables that already exist: a database migrated by another role
needs make db-reset once.

Usage: python scripts/db_roles.py (or make db-roles). Exits 0 when done, 1 when the
database refuses, 2 when settings are missing.
"""

import sys
from dataclasses import dataclass

import psycopg
from psycopg import sql
from psycopg.rows import TupleRow
from pydantic import PostgresDsn
from sqlalchemy import make_url

from finance.settings import APP_ROLE, OWNER_ROLE, SettingsError, load_settings

# Every power a login role could hold beyond its own objects, switched off.
NO_SPECIAL_POWERS = "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"


class SetupError(Exception):
    """Setup can't start. The message names settings, never their values."""


@dataclass(frozen=True, slots=True)
class Login:
    """Where and as whom to connect. Never printed: the password is in here."""

    host: str | None
    port: int | None
    user: str | None
    password: str | None
    database: str | None

    @classmethod
    def from_url(cls, url: PostgresDsn) -> Login:
        # SQLAlchemy's parser decodes %-escapes, so a password with @ or % comes out whole.
        parsed = make_url(str(url))
        return cls(parsed.host, parsed.port, parsed.username, parsed.password, parsed.database)

    def connect(self, database: str | None = None) -> psycopg.Connection[TupleRow]:
        # Autocommit: CREATE DATABASE can't run inside a transaction.
        return psycopg.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            dbname=database or self.database,
            autocommit=True,
        )


@dataclass(frozen=True, slots=True)
class Plan:
    admin: Login
    database: str
    passwords: dict[str, str]


def _required(url: PostgresDsn | None, setting: str) -> Login:
    if url is None:
        raise SetupError(f"{setting} is not set. Copy it from .env.example.")
    return Login.from_url(url)


def _password(login: Login, setting: str) -> str:
    if not login.password:
        raise SetupError(f"{setting} has no password.")
    return login.password


def make_plan() -> Plan:
    settings = load_settings()
    admin = _required(settings.database_admin_url, "DATABASE_ADMIN_URL")
    app = _required(settings.database_url, "DATABASE_URL")
    owner = _required(settings.migration_database_url, "MIGRATION_DATABASE_URL")
    if not app.database:
        raise SetupError("DATABASE_URL names no database.")
    if (owner.host, owner.port, owner.database) != (app.host, app.port, app.database):
        raise SetupError(
            "MIGRATION_DATABASE_URL and DATABASE_URL must name the same server and database."
        )
    return Plan(
        admin=admin,
        database=app.database,
        passwords={
            OWNER_ROLE: _password(owner, "MIGRATION_DATABASE_URL"),
            APP_ROLE: _password(app, "DATABASE_URL"),
        },
    )


def ensure_roles(connection: psycopg.Connection[TupleRow], plan: Plan) -> None:
    for role, password in plan.passwords.items():
        exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
        if exists is None:
            connection.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
        # Runs every time, so the attributes and password always match the settings.
        # PASSWORD can't take a bind parameter; Literal quotes it safely.
        connection.execute(
            sql.SQL("ALTER ROLE {} WITH LOGIN {} PASSWORD {}").format(
                sql.Identifier(role), sql.SQL(NO_SPECIAL_POWERS), sql.Literal(password)
            )
        )


def ensure_database(connection: psycopg.Connection[TupleRow], plan: Plan) -> None:
    database, owner, app = (
        sql.Identifier(plan.database),
        sql.Identifier(OWNER_ROLE),
        sql.Identifier(APP_ROLE),
    )
    exists = connection.execute(
        "SELECT 1 FROM pg_database WHERE datname = %s", (plan.database,)
    ).fetchone()
    if exists is None:
        connection.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(database, owner))
    else:
        connection.execute(sql.SQL("ALTER DATABASE {} OWNER TO {}").format(database, owner))
    # Only the named roles may connect. This also takes away TEMP, which nothing needs.
    connection.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database))
    connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, app))


def ensure_schema(connection: psycopg.Connection[TupleRow]) -> None:
    owner, app = sql.Identifier(OWNER_ROLE), sql.Identifier(APP_ROLE)
    # PostgreSQL 15 and later give public to pg_database_owner. Owning it outright lets
    # runway_owner create tables there; nothing else may.
    connection.execute(sql.SQL("ALTER SCHEMA public OWNER TO {}").format(owner))
    connection.execute(sql.SQL("REVOKE ALL ON SCHEMA public FROM PUBLIC"))
    # No default privileges: each migration grants runway_app what it needs, table by table.
    connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(app))


def main() -> int:
    try:
        plan = make_plan()
    except (SettingsError, SetupError) as error:
        print(error, file=sys.stderr)
        return 2
    step = "connect as DATABASE_ADMIN_URL"
    try:
        with plan.admin.connect() as connection:
            step = "create the roles"
            ensure_roles(connection, plan)
            step = f"create database {plan.database}"
            ensure_database(connection, plan)
        step = f"connect as DATABASE_ADMIN_URL to database {plan.database}"
        with plan.admin.connect(plan.database) as connection:
            step = f"set up schema public in {plan.database}"
            ensure_schema(connection)
    except psycopg.Error as error:
        # The error text can repeat connection details or a statement, so only its kind
        # and code are shown. `from None` isn't needed: nothing is raised past here.
        print(
            f"Could not {step}: {type(error).__name__} (SQLSTATE {error.sqlstate or 'none'})",
            file=sys.stderr,
        )
        return 1
    print(f"{OWNER_ROLE} owns database {plan.database}; {APP_ROLE} can connect to it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
