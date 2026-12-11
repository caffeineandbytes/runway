"""Database engine and session factory. No tables yet."""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def make_engine(database_url: str) -> Engine:
    return create_engine(database_url, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    # Commit explicitly; never autocommit or autoflush behind the caller's back.
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
