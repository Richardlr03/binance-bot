"""Builds the web API."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import (
    activity_routes,
    binance_routes,
    performance_routes,
    portfolio_routes,
    session_routes,
    status_routes,
)
from app.api.deps import refuse_other_sites
from app.core.db import make_database, make_engine
from app.core.settings import Settings, load_settings
from app.core.stamp import require_environment


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    engine = make_engine(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            # Checked here as well as in the `bot api` command, however the server was started.
            require_environment(engine, settings.environment)
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="Binance bot",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[Depends(refuse_other_sites)],
    )
    app.state.settings = settings
    app.state.database = make_database(engine)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    for routes in (
        session_routes,
        status_routes,
        binance_routes,
        portfolio_routes,
        performance_routes,
        activity_routes,
    ):
        app.include_router(routes.public)
        app.include_router(routes.private)

    @app.middleware("http")
    async def protect_responses(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def explain_bad_request(_: Request, error: RequestValidationError) -> JSONResponse:
        # The default answer repeats what was typed, which could be a password.
        fields = sorted({str(item["loc"][-1]) for item in error.errors()})
        return JSONResponse({"detail": f"Check these fields: {', '.join(fields)}."}, 422)

    return app
