"""set-password: set the password, or replace it and sign out every device.

Asks for the password twice without showing it, and never prints it. Connects as runway_app.
Exits 0 when it is set, 1 when the password is rejected, 2 when the command couldn't run.
"""

import getpass
import sys
import warnings
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from finance.db import make_engine, make_session_factory
from finance.db.audit import AuditWriteError
from finance.services.passwords import MIN_PASSWORD_LENGTH, password_problem, set_password
from finance.settings import SettingsError, load_settings

PROMPT = (
    f"New password, {MIN_PASSWORD_LENGTH} characters or more"
    " (use a password manager or several random words): "
)


def main() -> int:
    try:
        settings = load_settings()
    except SettingsError as error:
        return _fail(2, str(error))
    try:
        password, repeated = _ask_twice()
    except getpass.GetPassWarning:
        return _fail(2, "This needs a terminal that can hide what you type.")
    except EOFError, KeyboardInterrupt:
        return _fail(2, "\nCancelled. The password was not changed.")
    problem = password_problem(password)
    if problem is None and password != repeated:
        problem = "The two entries don't match."
    if problem is not None:
        return _fail(1, problem)
    try:
        _save(str(settings.database_url), password)
    except (SQLAlchemyError, AuditWriteError) as error:
        # Only the kind of error: its text can repeat connection details or a row.
        return _fail(2, f"Could not save the password: {type(error).__name__}")
    sys.stdout.write("Password set. All devices are signed out.\n")
    return 0


def _ask_twice() -> tuple[str, str]:
    with warnings.catch_warnings():
        # If getpass can't hide typing, it only warns and carries on. Stop instead.
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(PROMPT), getpass.getpass("Repeat it: ")


def _save(database_url: str, password: str) -> None:
    engine = make_engine(database_url)
    try:
        with make_session_factory(engine)() as session:
            set_password(session, password, now=datetime.now(UTC), correlation_id=uuid4())
            session.commit()
    finally:
        engine.dispose()


def _fail(exit_code: int, message: str) -> int:
    sys.stderr.write(f"{message}\n")
    return exit_code
