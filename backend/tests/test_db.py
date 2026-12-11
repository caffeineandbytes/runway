"""Acceptance test 6: a session opens against the compose database. Run with make test-db."""

import pytest
from sqlalchemy import text

from finance.db import make_engine, make_session_factory
from finance.settings import load_settings


@pytest.mark.db
def test_session_runs_select_one() -> None:
    engine = make_engine(str(load_settings().database_url))
    try:
        with make_session_factory(engine)() as session:
            assert session.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        engine.dispose()
