"""set-password when it stops before saving anything. tests/db covers setting a password."""

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

# Nothing listens on port 1.
URL_PASSWORD = "Pangolin-url-5772156649"
UNREACHABLE_URL = f"postgresql+psycopg://runway_app:{URL_PASSWORD}@127.0.0.1:1/db"

LONG_ENOUGH = "fake-password-one"


@pytest.fixture(autouse=True)
def unreachable_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", UNREACHABLE_URL)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("fake-password1", "fake-password1"),
        ("fake-pässword-one", "fake-pässword-one"),
        (LONG_ENOUGH, "fake-password-two"),
    ],
    ids=["14 characters", "not ASCII", "entries differ"],
)
def test_rejected_password_exits_1_without_repeating_it(
    run_set_password: Callable[[str, str], tuple[int, str]], first: str, second: str
) -> None:
    exit_code, output = run_set_password(first, second)
    assert exit_code == 1, output
    assert output.strip()
    assert first not in output
    assert second not in output


def test_piped_password_without_a_terminal_exits_2_unread() -> None:
    # Too short on purpose: a command that read it would reject it and exit 1.
    piped = "fake-piped"
    result = subprocess.run(
        [str(Path(sys.executable).with_name("set-password"))],
        input=f"{piped}\n{piped}\n",
        env=dict(os.environ),
        # getpass opens /dev/tty first. In a new session there is none, so this can't
        # hang waiting for someone to type.
        start_new_session=True,
        timeout=30,
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stdout + result.stderr
    assert "Traceback" not in output, output
    assert result.returncode == 2, output
    assert piped not in output


def test_unreachable_database_exits_2_and_prints_only_the_error_type(
    run_set_password: Callable[[str, str], tuple[int, str]],
) -> None:
    exit_code, output = run_set_password(LONG_ENOUGH, LONG_ENOUGH)
    assert exit_code == 2, output
    assert "OperationalError" in output
    assert "Traceback" not in output
    # The driver's own message starts like this, then gives the address.
    assert "connection to server" not in output
    assert URL_PASSWORD not in output
    assert LONG_ENOUGH not in output
