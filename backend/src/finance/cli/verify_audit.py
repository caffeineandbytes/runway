"""verify-audit: check the audit log's hash chain, as runway_app.

Prints event ids, kinds of problem, and counts, never what an event contains.
Exits 0 when the chain is intact, 1 when it has problems, 2 when it couldn't be checked.
"""

import sys

from sqlalchemy.exc import SQLAlchemyError

from finance.db import make_engine, make_session_factory
from finance.services.audit import ChainReport, verify_audit_chain
from finance.settings import SettingsError, load_settings


def main() -> int:
    try:
        settings = load_settings()
    except SettingsError as error:
        sys.stderr.write(f"{error}\n")
        return 2
    try:
        report = _check(str(settings.database_url))
    except SQLAlchemyError as error:
        # Only the kind of error: its text can repeat connection details.
        sys.stderr.write(
            f"Could not read the audit log through DATABASE_URL: {type(error).__name__}\n"
        )
        return 2
    sys.stdout.write(_render(report))
    return 1 if report.problems else 0


def _check(database_url: str) -> ChainReport:
    engine = make_engine(database_url)
    try:
        with make_session_factory(engine)() as session:
            return verify_audit_chain(session)
    finally:
        engine.dispose()


def _render(report: ChainReport) -> str:
    """One line for each bad row, then a summary."""
    kinds_by_event: dict[int, list[str]] = {}
    for problem in report.problems:
        kinds_by_event.setdefault(problem.event_id, []).append(problem.kind.value)
    lines = [f"Event {event_id}: {', '.join(kinds)}" for event_id, kinds in kinds_by_event.items()]
    lines.append(f"Events checked: {report.checked}. Bad rows: {len(kinds_by_event)}.")
    return "\n".join(lines) + "\n"
