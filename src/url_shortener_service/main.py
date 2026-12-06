import logging
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from redis.asyncio import Redis
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from src.url_shortener_service.logging_config import request_id_var, setup_logging
from src.url_shortener_service.rate_limit import limiter
from src.url_shortener_service.routers import health, redirect, tags, urls, users
from src.url_shortener_service.settings import settings

logger = logging.getLogger("url_shortener")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    app.state.redis = Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=1,
        socket_timeout=1,
    )
    yield
    await app.state.redis.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title="URL Shortener", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    Instrumentator().instrument(app).expose(app)
    app.state.limiter = limiter

    async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
        logger.warning(
            "rate limit exceeded",
            extra={
                "path": request.url.path,
                "client_ip": request.client.host if request.client else None,
            },
        )
        return _rate_limit_exceeded_handler(request, exc)

    app.add_exception_handler(RateLimitExceeded, rate_limit_handler)  # type: ignore[arg-type]

    app.include_router(health.router, tags=["health"])
    app.include_router(urls.router, prefix="/api/v1", tags=["urls"])
    app.include_router(users.router, prefix="/api/v1", tags=["users"])
    app.include_router(tags.router, prefix="/api/v1", tags=["tags"])
    app.include_router(redirect.router, tags=["redirect"])

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        request_id_var.set(request_id)
        start = time.perf_counter()

        response = await call_next(request)

        duration_ms = round((time.perf_counter() - start) * 1000, 1)
        if request.url.path != "/metrics":
            logger.info(
                "request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": duration_ms,
                    "client_ip": request.client.host if request.client else None,
                },
            )
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        logger.error(
            "unhandled error",
            exc_info=exc,
            extra={"method": request.method, "path": request.url.path},
        )
        if settings.environment == "development":
            detail = str(exc)
        else:
            detail = "An unexpected error occurred."
        return JSONResponse(
            status_code=500,
            content={"detail": detail, "request_id": request_id_var.get()},
        )

    return app


app = create_app()
