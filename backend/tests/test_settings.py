"""Settings errors name the variable, never its value. Each URL must use its own role."""

from pathlib import Path

import pytest

from finance.settings import ENV_FILE, SettingsError, load_settings

SECRET_LOOKING_VALUE = "not a url s3cr3t-Pa55w0rd"
APP_URL = "postgresql+psycopg://runway_app:p@localhost:5433/db"
OWNER_URL = "postgresql+psycopg://runway_owner:p@localhost:5433/db"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DATABASE_URL", "MIGRATION_DATABASE_URL", "DATABASE_ADMIN_URL", "APP_ORIGIN"):
        monkeypatch.delenv(name, raising=False)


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
    monkeypatch.setenv("DATABASE_URL", APP_URL)
    assert load_settings(env_file=None).database_url.scheme == "postgresql+psycopg"


def test_env_file_is_read(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql+psycopg://runway_app:p@localhost:5433/from_file\n")
    assert load_settings(env_file).database_url.path == "/from_file"


def test_environment_wins_over_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql+psycopg://runway_app:p@localhost:5433/from_file\n")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://runway_app:p@localhost:5433/from_env")
    assert load_settings(env_file).database_url.path == "/from_env"


def test_database_url_for_another_role_is_rejected_without_its_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An old .env that still points the app at the superuser.
    url = "postgresql+psycopg://runway:Old5uperPa55@localhost:5433/runway"
    monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(SettingsError, match="DATABASE_URL") as caught:
        load_settings(env_file=None)
    for text in (str(caught.value), repr(caught.value)):
        assert url not in text
        assert "Old5uperPa55" not in text
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_migration_database_url_for_another_role_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = "postgresql+psycopg://runway_app:Mig5ecret@localhost:5433/db"
    monkeypatch.setenv("DATABASE_URL", APP_URL)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", url)
    with pytest.raises(SettingsError, match="MIGRATION_DATABASE_URL") as caught:
        load_settings(env_file=None)
    for text in (str(caught.value), repr(caught.value)):
        assert url not in text
        assert "Mig5ecret" not in text


def test_settings_load_with_only_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", APP_URL)
    settings = load_settings(env_file=None)
    assert settings.migration_database_url is None
    assert settings.database_admin_url is None


def test_all_three_urls_load(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", APP_URL)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", OWNER_URL)
    # The superuser's name depends on the server, so the admin URL has no role guard.
    monkeypatch.setenv("DATABASE_ADMIN_URL", "postgresql+psycopg://postgres:p@localhost:5433/db")
    settings = load_settings(env_file=None)
    assert settings.migration_database_url is not None
    assert settings.database_admin_url is not None


def test_default_env_file_is_the_repo_root_one(repo_root: Path) -> None:
    assert repo_root / ".env" == ENV_FILE


@pytest.mark.parametrize("origin", ["https://runway.example.ts.net", "http://localhost:5173"])
def test_app_origin_as_a_browser_sends_it_loads(
    monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", APP_URL)
    monkeypatch.setenv("APP_ORIGIN", origin)
    assert load_settings(env_file=None).app_origin == origin


@pytest.mark.parametrize(
    "origin",
    [
        "http://example.com",
        "http://localhost:5173/",
        "https://runway.example.ts.net:443",
        "http://localhost:80",
    ],
    ids=["http off localhost", "trailing slash", "default https port", "default http port"],
)
def test_app_origin_no_browser_would_send_is_rejected_without_its_value(
    monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", APP_URL)
    monkeypatch.setenv("APP_ORIGIN", origin)
    with pytest.raises(SettingsError, match="APP_ORIGIN") as caught:
        load_settings(env_file=None)
    for text in (str(caught.value), repr(caught.value)):
        assert origin not in text


@pytest.mark.parametrize("ui_dir", ["", "frontend/dist"], ids=["empty", "relative"])
def test_ui_dir_that_is_not_absolute_is_rejected(
    monkeypatch: pytest.MonkeyPatch, ui_dir: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", APP_URL)
    monkeypatch.setenv("UI_DIR", ui_dir)
    with pytest.raises(SettingsError, match=r"UI_DIR \(value_error\)"):
        load_settings(env_file=None)
