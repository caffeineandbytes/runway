"""Acceptance test 8: settings errors name the variable, never its value."""

from pathlib import Path

import pytest

from finance.settings import SettingsError, load_settings

SECRET_LOOKING_VALUE = "not a url s3cr3t-Pa55w0rd"


@pytest.fixture(autouse=True)
def no_env_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Run where no .env exists, so only the environment counts.
    work = tmp_path / "a" / "b"
    work.mkdir(parents=True)
    monkeypatch.chdir(work)
    monkeypatch.delenv("DATABASE_URL", raising=False)


def test_invalid_database_url_names_the_setting_but_not_its_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", SECRET_LOOKING_VALUE)
    with pytest.raises(SettingsError) as caught:
        load_settings()
    error = caught.value
    assert "DATABASE_URL" in str(error)
    assert "s3cr3t" not in str(error)
    assert "s3cr3t" not in repr(error)
    assert error.__cause__ is None
    assert error.__suppress_context__


def test_wrong_scheme_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "mysql://user:s3cr3t@localhost/db")
    with pytest.raises(SettingsError, match="DATABASE_URL") as caught:
        load_settings()
    assert "s3cr3t" not in str(caught.value)


def test_missing_database_url_names_the_setting() -> None:
    with pytest.raises(SettingsError, match=r"DATABASE_URL \(missing\)"):
        load_settings()


def test_valid_database_url_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5433/db")
    assert load_settings().database_url.scheme == "postgresql+psycopg"
