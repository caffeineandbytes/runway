"""The one middleware: checks where writes come from, hides unexpected errors, and adds the
security headers to every response, UI files included.
"""

import logging
import traceback
from typing import cast

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from finance.settings import Settings

logger = logging.getLogger(__name__)

READ_METHODS = {"GET", "HEAD", "OPTIONS"}

CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    # Browsers must trust the Content-Type and not guess another from the contents.
    "X-Content-Type-Options": "nosniff",
    # Not no-referrer: with it, browsers can send "Origin: null" on the app's own writes,
    # which the origin check refuses. Other sites get no referrer either way.
    "Referrer-Policy": "same-origin",
}


class SecurityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                headers = MutableHeaders(scope=message)
                headers.update(SECURITY_HEADERS)
            await send(message)

        if _is_write_from_elsewhere(scope):
            refusal = JSONResponse({"detail": "wrong_origin"}, status_code=403)
            await refusal(scope, receive, send_with_headers)
            return

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception as error:  # noqa: BLE001 - whatever it is, its message stays private
            # Not raised again: the server would log its message, and PostgreSQL's messages
            # can quote a whole row, hashes included.
            logger.error("Unexpected error: %s", _describe(error))
            if not response_started:
                failure = JSONResponse({"detail": "internal_error"}, status_code=500)
                await failure(scope, receive, send_with_headers)


def _is_write_from_elsewhere(scope: Scope) -> bool:
    if scope["method"] in READ_METHODS:
        return False
    settings = cast("Settings", scope["app"].state.settings)
    # A missing Origin is None, which never matches.
    return Headers(scope=scope).get("origin") != settings.app_origin


def _describe(error: Exception) -> str:
    """The error's type and where it happened, without its message."""
    frames = traceback.extract_tb(error.__traceback__)
    locations = [f"  {frame.filename}:{frame.lineno} in {frame.name}" for frame in frames]
    return "\n".join([type(error).__name__, *locations])
