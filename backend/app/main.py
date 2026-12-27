"""FastAPI application: a stateless REST API. Any replica can serve any request."""
import logging
from contextlib import asynccontextmanager

from azure.cosmos.exceptions import CosmosHttpResponseError
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import Settings, get_settings
from .errors import ApiError
from .jobqueue import JobQueue
from .observability import INSTANCE, RequestContextMiddleware, configure_observability, log
from .routers import auth, videos
from .storage import BlobStorage
from .store import Store


async def api_error(_: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(exc.payload, exc.status, exc.headers)


async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    payload: dict[str, list[str]] = {}
    for error in exc.errors():
        field = str(error["loc"][-1]) if len(error["loc"]) > 1 else "detail"
        payload.setdefault(field, []).append(error["msg"].removeprefix("Value error, "))
    return JSONResponse(payload, 400)


async def cosmos_error(_: Request, exc: CosmosHttpResponseError) -> JSONResponse:
    """Reached only after the SDK's own bounded retries. Tell the client to back off, reveal nothing."""
    log("cosmos request failed", logging.ERROR, cosmos_status=exc.status_code)
    return JSONResponse({"detail": "The database is busy. Please try again."}, 503, {"Retry-After": "2"})


def create_app(settings: Settings | None = None, storage=None, queue=None) -> FastAPI:
    settings = settings or get_settings()
    if len(settings.jwt_secret) < 32:
        raise RuntimeError("JWT_SECRET must be set to at least 32 random characters.")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        state = app.state
        state.settings = settings
        # Clients are created once and reused; opening a connection per request would waste time and sockets.
        state.store = Store(settings)
        state.storage = storage or BlobStorage(settings)
        state.queue = queue or JobQueue(settings)
        await state.store.open()
        yield
        await state.store.close()
        for client, injected in ((state.storage, storage), (state.queue, queue)):
            if not injected:
                await client.close()

    app = FastAPI(
        title="ClipStream API", version="2.0.0", lifespan=lifespan, docs_url="/api/docs", redoc_url=None,
        openapi_url="/api/openapi.json",
    )  # fmt: skip
    app.add_exception_handler(ApiError, api_error)
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(CosmosHttpResponseError, cosmos_error)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Instance", "X-Request-ID", "X-Request-Charge"],
        max_age=3600,
    )
    app.add_middleware(RequestContextMiddleware)

    @app.get("/api/health/", tags=["health"])
    async def live():
        """Liveness: is the process running? It ignores dependencies, so a database outage causes no restarts."""
        return {"status": "ok", "instance": INSTANCE, "version": settings.app_version}

    @app.get("/api/health/ready/", tags=["health"])
    async def ready(request: Request):
        """Readiness: can this replica reach the database?"""
        try:
            await request.app.state.store.ping()
        except Exception as exc:
            log("readiness check failed", logging.WARNING, error=type(exc).__name__)
            body = {"status": "unavailable", "database": "error", "instance": INSTANCE}
            return JSONResponse(body, 503)
        return {"status": "ok", "database": "ok", "instance": INSTANCE}

    app.include_router(auth.router)
    app.include_router(videos.router)
    return app


def __getattr__(name: str):
    """`uvicorn app.main:app` builds the app on first access, so importing this module has no side effects."""
    if name == "app":
        configure_observability()  # must run before FastAPI is instantiated, to be instrumented
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)
