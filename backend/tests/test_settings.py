"""Acceptance test 8: settings errors name the variable, never its value."""

from pathlib import Path

import pytest

from finance.settings import ENV_FILE, SettingsError, load_settings

SECRET_LOOKING_VALUE = "not a url s3cr3t-Pa55w0rd"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)


def test_invalid_database_url_names_the_setting_but_not_its_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", SECRET_LOOKING_VALUE)
    with pytest.raises(SettingsError) as caught:
        load_settings(env_file=None)
    error = caught.value
    assert "DATABASE_URL" in str(error)
    assert "s3cr3t" not in str(error)
    assert "s3cr3t" not in repr(error)
    assert error.__cause__ is None
    assert error.__suppress_context__


def test_wrong_scheme_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "mysql://user:s3cr3t@localhost/db")
    with pytest.raises(SettingsError, match="DATABASE_URL") as caught:
        load_settings(env_file=None)
    assert "s3cr3t" not in str(caught.value)


def test_missing_database_url_names_the_setting() -> None:
    with pytest.raises(SettingsError, match=r"DATABASE_URL \(missing\)"):
        load_settings(env_file=None)


def test_valid_database_url_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5433/db")
    assert load_settings(env_file=None).database_url.scheme == "postgresql+psycopg"


def test_env_file_is_read(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql+psycopg://u:p@localhost:5433/from_file\n")
    assert load_settings(env_file).database_url.path == "/from_file"


def test_environment_wins_over_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql+psycopg://u:p@localhost:5433/from_file\n")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5433/from_env")
    assert load_settings(env_file).database_url.path == "/from_env"


def test_default_env_file_is_the_repo_root_one(repo_root: Path) -> None:
    assert repo_root / ".env" == ENV_FILE
