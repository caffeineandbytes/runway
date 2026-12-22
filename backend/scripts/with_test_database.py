"""Run a command with DATABASE_URL and MIGRATION_DATABASE_URL pointed at the test database.

The test database has the development database's name plus _test (runway becomes
runway_test): same server, roles, and passwords. DATABASE_ADMIN_URL is left alone, since
the bootstrap script only uses it to create the test database.

Usage: python scripts/with_test_database.py COMMAND [ARGS...]
"""

import os
import sys

from pydantic import PostgresDsn
from sqlalchemy import make_url

from finance.settings import SettingsError, load_settings

TEST_SUFFIX = "_test"


def to_test_database(url: PostgresDsn) -> str:
    parsed = make_url(str(url))
    database = parsed.database or ""
    if not database.endswith(TEST_SUFFIX):
        database += TEST_SUFFIX
    return parsed.set(database=database).render_as_string(hide_password=False)


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    try:
        settings = load_settings()
    except SettingsError as error:
        sys.exit(str(error))
    if settings.migration_database_url is None:
        sys.exit("MIGRATION_DATABASE_URL is not set. Copy it from .env.example.")
    os.environ["DATABASE_URL"] = to_test_database(settings.database_url)
    os.environ["MIGRATION_DATABASE_URL"] = to_test_database(settings.migration_database_url)
    command = sys.argv[1:]
    # Replaces this process, so the command's exit code is make's exit code.
    os.execvp(command[0], command)  # noqa: S606 - runs the command make passes in


if __name__ == "__main__":
    main()
