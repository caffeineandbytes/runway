"""The app's own list of its routes, for tests that must cover every one."""

from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.routing import iter_route_contexts

READ_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass(frozen=True)
class RouteCall:
    operation_id: str | None
    method: str
    path: str


def every_route(app: FastAPI) -> list[RouteCall]:
    calls: list[RouteCall] = []
    for context in iter_route_contexts(app.routes):
        assert context.path is not None
        assert context.methods, f"{context.path} doesn't say which methods it takes"
        operation_id: str | None = getattr(context, "operation_id", None)
        calls.extend(
            RouteCall(operation_id, method, context.path) for method in sorted(context.methods)
        )
    return calls
