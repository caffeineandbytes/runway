"""Runtime settings, read from the environment or the repo-root .env file."""

import re
from pathlib import Path

from pydantic import PostgresDsn, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/src/finance/settings.py -> repo root. Found the same way from any working directory.
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"

APP_ROLE = "runway_app"
OWNER_ROLE = "runway_owner"

# Lowercase, with an optional port and nothing after it.
ORIGIN_PATTERN = re.compile(
    r"(https://[a-z0-9-]+(\.[a-z0-9-]+)*|http://localhost)(:[1-9][0-9]{0,4})?"
)
# Browsers leave a scheme's default port out of Origin.
DEFAULT_PORTS = {"https": "443", "http": "80"}


class SettingsError(Exception):
    """Settings are missing or invalid. The message names settings, never their values."""


def _require_role(url: PostgresDsn, role: str) -> PostgresDsn:
    # Every host entry of a PostgreSQL DSN carries its own username.
    if {host["username"] for host in url.hosts()} != {role}:
        # Names the role only. load_settings drops the input value from the error.
        raise ValueError(f"must connect as {role}")
    return url


class Settings(BaseSettings):
    # The environment wins over the .env file.
    model_config = SettingsConfigDict(env_file_encoding="utf-8", extra="ignore", frozen=True)

    # runway_app: the API, the worker, and verify-audit.
    database_url: PostgresDsn
    # runway_owner: Alembic and the database test setup. Optional, so the API and worker
    # never need the owner's password.
    migration_database_url: PostgresDsn | None = None
    # The superuser: only scripts/db_roles.py. No role guard, since its name depends on
    # the PostgreSQL install.
    database_admin_url: PostgresDsn | None = None
    # The app's address, exactly as browsers send it in Origin.
    app_origin: str = "http://localhost:5173"
    # Absolute path of the built UI. Unset in development.
    ui_dir: Path | None = None

    # The role guard. An old .env that still points the app at the superuser fails at
    # startup instead of quietly running with every permission.
    @field_validator("database_url")
    @classmethod
    def _database_url_is_the_app_role(cls, url: PostgresDsn) -> PostgresDsn:
        return _require_role(url, APP_ROLE)

    @field_validator("migration_database_url")
    @classmethod
    def _migration_url_is_the_owner_role(cls, url: PostgresDsn | None) -> PostgresDsn | None:
        return None if url is None else _require_role(url, OWNER_ROLE)

    @field_validator("app_origin")
    @classmethod
    def _app_origin_is_what_browsers_send(cls, origin: str) -> str:
        scheme, _, rest = origin.partition("://")
        port = rest.partition(":")[2]
        if not ORIGIN_PATTERN.fullmatch(origin) or port == DEFAULT_PORTS[scheme]:
            raise ValueError("must be https://host or http://localhost, as browsers send it")
        return origin

    # A relative path, or an empty value, would serve files from wherever the server started.
    @field_validator("ui_dir")
    @classmethod
    def _ui_dir_is_absolute(cls, ui_dir: Path | None) -> Path | None:
        if ui_dir is not None and not ui_dir.is_absolute():
            raise ValueError("must be an absolute path")
        return ui_dir


def load_settings(env_file: Path | None = ENV_FILE) -> Settings:
    """Load settings, failing with the names of bad settings and none of their values.

    env_file=None reads the environment only.
    """
    try:
        # Fields come from the environment and env_file, not from arguments.
        return Settings(_env_file=env_file)  # pyright: ignore[reportCallIssue]
    except ValidationError as error:
        problems = sorted(
            {
                # A model-level error has no field location; name it generically.
                f"{str(detail['loc'][0]).upper() if detail['loc'] else 'SETTINGS'} "
                f"({detail['type']})"
                for detail in error.errors(include_input=False, include_url=False)
            }
        )
        message = "Missing or invalid settings: " + ", ".join(problems)
        # `from None` drops the original error, whose text includes the input value.
        raise SettingsError(message) from None
