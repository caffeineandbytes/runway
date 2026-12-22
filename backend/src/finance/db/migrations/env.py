"""Alembic environment. Online migrations only, as runway_owner via MIGRATION_DATABASE_URL."""

from logging.config import fileConfig

from alembic import context

from finance.db import Base, make_engine
from finance.settings import load_settings

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def run_migrations_online() -> None:
    url = load_settings().migration_database_url
    if url is None:
        # Migrations run as the schema owner, never as the app role.
        raise SystemExit("MIGRATION_DATABASE_URL is not set. Copy it from .env.example.")
    engine = make_engine(str(url))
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
