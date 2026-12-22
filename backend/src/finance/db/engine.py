"""Database engine and session factory."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def make_engine(database_url: str) -> Engine:
    return create_engine(
        database_url,
        pool_pre_ping=True,
        # Timestamps come back in UTC, whatever the server's time zone.
        connect_args={"options": "-c TimeZone=UTC"},
        # Keeps amounts, descriptions, and payloads out of SQLAlchemy's error messages.
        hide_parameters=True,
    )


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    # Commit explicitly; never autocommit or autoflush behind the caller's back.
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
