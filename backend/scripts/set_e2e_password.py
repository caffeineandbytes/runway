"""Set the test database's password to E2E_PASSWORD, for the end-to-end tests.

Refuses any database whose name doesn't end in _test.

Usage: python scripts/set_e2e_password.py (make e2e runs it)
"""

import os
import sys
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import make_url

from finance.db import make_engine, make_session_factory
from finance.services.passwords import set_password
from finance.settings import SettingsError, load_settings


def main() -> None:
    password = os.environ.get("E2E_PASSWORD")
    if not password:
        sys.exit("E2E_PASSWORD is not set. Use make e2e.")
    try:
        database_url = str(load_settings().database_url)
    except SettingsError as error:
        sys.exit(str(error))
    if not (make_url(database_url).database or "").endswith("_test"):
        sys.exit("DATABASE_URL must name a database that ends in _test. Use make e2e.")
    engine = make_engine(database_url)
    try:
        with make_session_factory(engine)() as session:
            set_password(session, password, now=datetime.now(UTC), correlation_id=uuid4())
            session.commit()
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
