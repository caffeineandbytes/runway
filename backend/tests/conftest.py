from collections.abc import Callable
from pathlib import Path

import pytest

from finance.cli.set_password import main as set_password_main

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


@pytest.fixture
def backend_dir() -> Path:
    return BACKEND_DIR


@pytest.fixture
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture
def run_set_password(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[[str, str], tuple[int, str]]:
    """Runs set-password with two typed entries. Returns its exit code and all its output.

    Replaces getpass.getpass, which reads from the terminal, so the command has to call it
    through the getpass module.
    """

    def run(first: str, second: str) -> tuple[int, str]:
        entries = iter((first, second))

        def typed(*_args: object, **_kwargs: object) -> str:
            return next(entries)

        monkeypatch.setattr("getpass.getpass", typed)
        capsys.readouterr()
        exit_code = set_password_main()
        printed = capsys.readouterr()
        return exit_code, printed.out + printed.err

    return run
