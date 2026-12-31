"""The answer to a request that fails validation."""

import json

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import Response


async def answer_invalid_request(_request: Request, error: RequestValidationError) -> Response:
    """A 422 saying what is wrong and where, without the values that were sent."""
    # FastAPI's own answer adds input and ctx, which repeat names and amounts.
    detail = [{name: item[name] for name in ("type", "loc", "msg")} for item in error.errors()]
    # A safeguard: JSONResponse can't encode a lone surrogate, and would answer 500 if one
    # reached loc. No known request gets one there. This escapes everything to ASCII.
    content = json.dumps({"detail": detail}, allow_nan=False)
    return Response(content, status_code=422, media_type="application/json")
