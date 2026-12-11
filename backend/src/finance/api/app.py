"""FastAPI application factory."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from finance.api.health import router as health_router
from finance.db import make_engine, make_session_factory
from finance.settings import Settings, load_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. Settings load at startup, so building it needs no environment."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        resolved = settings if settings is not None else load_settings()
        engine = make_engine(str(resolved.database_url))
        app.state.settings = resolved
        app.state.session_factory = make_session_factory(engine)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="Runway", version="0.1.0", lifespan=lifespan)
    app.include_router(health_router)
    return app
