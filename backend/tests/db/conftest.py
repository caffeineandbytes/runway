"""Fixtures for database tests, which run against runway_test through make test-db.

Every engine checks current_database() before any test uses it, so a misconfigured run
stops instead of touching the development database.
"""

from collections.abc import Callable, Iterator
from contextlib import ExitStack

import pytest
from fastapi.testclient import TestClient
from pydantic import PostgresDsn
from sqlalchemy import Engine, make_url, text
from sqlalchemy.orm import Session, sessionmaker

from finance.api.app import create_app
from finance.db import make_engine, make_session_factory
from finance.settings import Settings, load_settings

from .sign_in_support import OLD_PASSWORD, save_password, signed_in_token

TEST_DATABASE_SUFFIX = "_test"


def with_database(url: PostgresDsn | str, database: str) -> str:
    """The same URL, password included, pointing at another database."""
    return make_url(str(url)).set(database=database).render_as_string(hide_password=False)


def _guarded_engine(url: str, setting: str) -> Engine:
    engine = make_engine(url)
    with engine.connect() as connection:
        name = str(connection.execute(text("SELECT current_database()")).scalar_one())
    if not name.endswith(TEST_DATABASE_SUFFIX):
        engine.dispose()
        pytest.exit(
            f"{setting} points at a database whose name doesn't end in {TEST_DATABASE_SUFFIX}. "
            "Database tests must run against a test database: use make test-db.",
            returncode=pytest.ExitCode.USAGE_ERROR,
        )
    return engine


def _required(url: PostgresDsn | None, setting: str) -> PostgresDsn:
    if url is None:
        pytest.exit(f"{setting} is not set.", returncode=pytest.ExitCode.USAGE_ERROR)
    return url


@pytest.fixture(scope="session")
def db_settings() -> Settings:
    return load_settings()


@pytest.fixture(scope="session")
def app_engine(db_settings: Settings) -> Iterator[Engine]:
    engine = _guarded_engine(str(db_settings.database_url), "DATABASE_URL")
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def owner_engine(db_settings: Settings) -> Iterator[Engine]:
    url = _required(db_settings.migration_database_url, "MIGRATION_DATABASE_URL")
    engine = _guarded_engine(str(url), "MIGRATION_DATABASE_URL")
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def admin_engine(db_settings: Settings, app_engine: Engine) -> Iterator[Engine]:
    """The superuser, connected to the test database rather than the one in its URL."""
    url = _required(db_settings.database_admin_url, "DATABASE_ADMIN_URL")
    database = app_engine.url.database
    assert database is not None
    engine = _guarded_engine(with_database(url, database), "DATABASE_ADMIN_URL")
    yield engine
    engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def _test_database_only(app_engine: Engine, owner_engine: Engine) -> None:
    """Runs the database-name check before the first test, even one that uses no engine."""


@pytest.fixture(scope="session")
def test_support(owner_engine: Engine) -> None:
    """A table for tests that need a change to go with an audit event.

    It is kept separate from the real tables, and the app role can't create it. This
    schema lives only in the test database; it isn't a migration.
    """
    with owner_engine.begin() as connection:
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS test_support"))
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS test_support.widgets ("
                " id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,"
                " name text NOT NULL)"
            )
        )
        connection.execute(text("GRANT USAGE ON SCHEMA test_support TO runway_app"))
        connection.execute(
            text("GRANT SELECT, INSERT, UPDATE ON test_support.widgets TO runway_app")
        )


@pytest.fixture(scope="session")
def app_sessions(app_engine: Engine) -> sessionmaker[Session]:
    """Sessions as the app role, the way services get them."""
    return make_session_factory(app_engine)


@pytest.fixture
def clean_audit_log(owner_engine: Engine, test_support: None) -> None:
    """Empties audit_events and widgets before a test. Only the owner can: the app role
    can't delete audit events, by design."""
    with owner_engine.begin() as connection:
        # A test that failed with a transaction still open would otherwise hang the run.
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("TRUNCATE audit_events, test_support.widgets"))


@pytest.fixture
def clean_sign_in(owner_engine: Engine) -> None:
    """Empties users, sessions, and audit_events before a test. Only the owner can."""
    with owner_engine.begin() as connection:
        # A test that failed with a transaction still open would otherwise hang the run.
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("TRUNCATE users, sessions, audit_events"))


@pytest.fixture
def clean_ledger(owner_engine: Engine) -> None:
    """Empties the ledger and idempotency keys, and removes money accounts, before a test.

    Only the owner can. The accounts the migration adds stay.
    """
    with owner_engine.begin() as connection:
        # A test that failed with a transaction still open would otherwise hang the run.
        connection.execute(text("SET LOCAL lock_timeout = '5s'"))
        connection.execute(text("TRUNCATE entries, transactions, idempotency_keys"))
        connection.execute(
            text(
                "DELETE FROM accounts"
                " WHERE type IN ('checking', 'savings', 'credit_card', 'cash', 'loan')"
            )
        )


@pytest.fixture
def new_device(db_settings: Settings, clean_sign_in: None) -> Iterator[Callable[[], TestClient]]:
    """Makes browsers that aren't signed in, each with its own cookies.

    The address is https because the session cookie is Secure.
    """
    with ExitStack() as devices:

        def make() -> TestClient:
            client = TestClient(
                create_app(db_settings),
                base_url="https://testserver",
                headers={"Origin": db_settings.app_origin},
                # A server error comes back as a response, the way a browser would see it.
                raise_server_exceptions=False,
            )
            return devices.enter_context(client)

        yield make


@pytest.fixture
def signed_in_device(
    app_sessions: sessionmaker[Session], new_device: Callable[[], TestClient]
) -> TestClient:
    """A browser that is signed in."""
    save_password(app_sessions, OLD_PASSWORD)
    device = new_device()
    signed_in_token(device, OLD_PASSWORD)
    return device
