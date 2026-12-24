"""Signing in, checking whether you are, and signing out."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, SecretStr

from finance.api.auth import (
    clear_session_cookie,
    require_session,
    session_factory,
    set_session_cookie,
)
from finance.services import sessions
from finance.services.passwords import sign_in_with_password

public_router = APIRouter()
protected_router = APIRouter()


class SignInRequest(BaseModel):
    # SecretStr, so it can't show up in a repr.
    password: SecretStr


@public_router.post("/session", operation_id="signIn", status_code=204)
def sign_in(body: SignInRequest, request: Request, response: Response) -> None:
    with session_factory(request)() as session:
        token = sign_in_with_password(
            session,
            body.password.get_secret_value(),
            now=datetime.now(UTC),
            correlation_id=uuid4(),
        )
        if token is None:
            raise HTTPException(status_code=401, detail="wrong_password")
        session.commit()
    set_session_cookie(response, token)


@protected_router.get("/session", operation_id="getSession", status_code=204)
def get_session() -> None:
    """Answers 204 when signed in. The router's dependency answers 401 when not."""


@protected_router.delete("/session", operation_id="signOut", status_code=204)
def sign_out(
    signed_in: Annotated[sessions.SignedIn, Depends(require_session)],
    request: Request,
    response: Response,
) -> None:
    with session_factory(request)() as session:
        sessions.sign_out(session, signed_in, now=datetime.now(UTC), correlation_id=uuid4())
        session.commit()
    clear_session_cookie(response)
