"""FastAPI application factory."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI
from fastapi.exceptions import RequestValidationError

from finance.api import accounts, health, session
from finance.api.auth import require_session
from finance.api.errors import answer_invalid_request
from finance.api.middleware import SecurityMiddleware
from finance.db import make_engine, make_session_factory
from finance.settings import Settings, SettingsError, load_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. Settings load at startup, so building it needs no environment."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        resolved = settings if settings is not None else load_settings()
        if resolved.ui_dir is not None:
            # API routes match first. A folder that doesn't exist stops startup.
            app.frontend("/", directory=resolved.ui_dir, fallback=None, check_dir=True)
            # Without this, a project folder set by mistake would have its .env served.
            if not (resolved.ui_dir / "index.html").is_file():
                raise SettingsError("UI_DIR must be the built UI's folder, with an index.html")
        engine = make_engine(str(resolved.database_url))
        app.state.settings = resolved
        app.state.session_factory = make_session_factory(engine)
        try:
            yield
        finally:
            engine.dispose()

    # No documentation pages: they would be public, and the content security policy would
    # break them.
    app = FastAPI(
        title="Runway",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(SecurityMiddleware)
    app.exception_handler(RequestValidationError)(answer_invalid_request)
    app.include_router(_public_routes())
    app.include_router(_protected_routes())
    return app


def _public_routes() -> APIRouter:
    """Routes anyone who can reach the server may call. Keep this list short."""
    router = APIRouter(prefix="/api")
    router.include_router(health.router)
    router.include_router(session.public_router)
    return router


def _protected_routes() -> APIRouter:
    """Every other route. The dependency answers 401 without a session."""
    router = APIRouter(prefix="/api", dependencies=[Depends(require_session)])
    router.include_router(session.protected_router)
    router.include_router(accounts.router)
    return router
