"""Runtime settings, read from the environment or the repo-root .env file."""

from pathlib import Path

from pydantic import PostgresDsn, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/src/finance/settings.py -> repo root. Found the same way from any working directory.
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class SettingsError(Exception):
    """Settings are missing or invalid. The message names settings, never their values."""


class Settings(BaseSettings):
    # The environment wins over the .env file.
    model_config = SettingsConfigDict(env_file_encoding="utf-8", extra="ignore", frozen=True)

    database_url: PostgresDsn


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
