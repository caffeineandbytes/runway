"""A session opens as the app role, and the test_support table is usable by it."""

import pytest
from sqlalchemy import Engine, text

from finance.db import make_session_factory

pytestmark = pytest.mark.db


def test_session_runs_select_one(app_engine: Engine) -> None:
    with make_session_factory(app_engine)() as session:
        assert session.execute(text("SELECT 1")).scalar_one() == 1


@pytest.mark.usefixtures("test_support")
def test_app_role_can_insert_and_update_widgets(app_engine: Engine) -> None:
    with app_engine.connect() as connection:
        widget_id = connection.execute(
            text("INSERT INTO test_support.widgets (name) VALUES ('a') RETURNING id")
        ).scalar_one()
        connection.execute(
            text("UPDATE test_support.widgets SET name = 'b' WHERE id = :id"), {"id": widget_id}
        )
        name = connection.execute(
            text("SELECT name FROM test_support.widgets WHERE id = :id"), {"id": widget_id}
        ).scalar_one()
        assert name == "b"
        connection.rollback()
