"""Alembic environment. Online migrations only, using DATABASE_URL from settings."""

from logging.config import fileConfig

from alembic import context

from finance.db import Base, make_engine
from finance.settings import load_settings

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def run_migrations_online() -> None:
    engine = make_engine(str(load_settings().database_url))
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline migrations are not supported. Run against a database.")
run_migrations_online()
