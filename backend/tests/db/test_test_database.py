"""Database tests refuse to run against a database whose name doesn't end in _test."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import make_url

from finance.settings import Settings

pytestmark = pytest.mark.db


def on_non_test_database(url: object) -> str:
    # postgres always exists, and both roles can connect to it through PUBLIC.
    return make_url(str(url)).set(database="postgres").render_as_string(hide_password=False)


# Each case points one URL at the wrong database and selects a test that doesn't use
# that URL's engine. The run can then only stop if the autouse _test_database_only
# fixture checked the other engine too. Keep it that way when renaming tests.
@pytest.mark.parametrize(
    ("wrong_setting", "selected_test"),
    [
        # Uses only owner_engine, so app_engine's guard has to stop the run.
        ("DATABASE_URL", "tests/db/test_roles.py::test_app_role_owns_nothing"),
        # Uses only app_engine, so owner_engine's guard has to stop the run.
        ("MIGRATION_DATABASE_URL", "tests/db/test_session.py::test_session_runs_select_one"),
    ],
)
def test_run_stops_before_any_test_on_a_non_test_database(
    backend_dir: Path, db_settings: Settings, wrong_setting: str, selected_test: str
) -> None:
    urls = {
        "DATABASE_URL": str(db_settings.database_url),
        "MIGRATION_DATABASE_URL": str(db_settings.migration_database_url),
    }
    urls[wrong_setting] = on_non_test_database(urls[wrong_setting])
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-m", "db", "-p", "no:cacheprovider", selected_test],
        cwd=backend_dir,
        env={**os.environ, **urls},
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == pytest.ExitCode.USAGE_ERROR, result.stdout + result.stderr
    assert "doesn't end in _test" in result.stdout
    assert "passed" not in result.stdout
