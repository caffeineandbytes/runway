"""Runtime settings, read from the environment or a .env file."""

from pydantic import PostgresDsn, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class SettingsError(Exception):
    """Settings are missing or invalid. The message names settings, never their values."""


class Settings(BaseSettings):
    # The repo-root .env when run from backend/, then a local one. The environment wins.
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    database_url: PostgresDsn


def load_settings() -> Settings:
    """Load settings, failing with the names of bad settings and none of their values."""
    try:
        return Settings()  # pyright: ignore[reportCallIssue]  # fields come from the environment
    except ValidationError as error:
        problems = sorted(
            {
                f"{str(detail['loc'][0]).upper()} ({detail['type']})"
                for detail in error.errors(include_input=False, include_url=False)
            }
        )
        message = "Missing or invalid settings: " + ", ".join(problems)
        # `from None` drops the original error, whose text includes the input value.
        raise SettingsError(message) from None
