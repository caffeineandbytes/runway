"""Who is signed in: the session cookie and the check that protected routes share."""

from datetime import UTC, datetime
from typing import cast

from fastapi import HTTPException, Request, Response
from sqlalchemy.orm import Session, sessionmaker

from finance.services.sessions import MAX_AGE, SignedIn, authenticate

COOKIE = "runway_session"


def session_factory(request: Request) -> sessionmaker[Session]:
    return cast("sessionmaker[Session]", request.app.state.session_factory)


def require_session(request: Request) -> SignedIn:
    """Dependency: answers 401 unless the request's cookie belongs to a live session."""
    token = request.cookies.get(COOKIE)
    signed_in = None
    if token is not None:
        with session_factory(request)() as session:
            signed_in = authenticate(session, token, now=datetime.now(UTC))
            # Saves the last-used time before the route runs, so reads count as use too.
            session.commit()
    if signed_in is None:
        raise HTTPException(status_code=401, detail="not_signed_in")
    return signed_in


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(MAX_AGE.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
