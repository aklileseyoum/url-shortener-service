import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from redis.asyncio import Redis
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from src.url_shortener_service.rate_limit import limiter
from src.url_shortener_service.routers import health, tags, urls, users
from src.url_shortener_service.settings import settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True)
    yield
    await app.state.redis.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title="URL Shortener", lifespan=lifespan)
    Instrumentator().instrument(app).expose(app)
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]
    app.include_router(health.router, tags=["health"])
    app.include_router(urls.router, tags=["urls"])
    app.include_router(users.router, tags=["users"])
    app.include_router(tags.router, tags=["tags"])

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        start_time = time.time()
        response = await call_next(request)
        duration = time.time() - start_time
        print(
            f"{request.method} {request.url.path} - {response.status_code} - {duration:.3f}s"
        )
        return response

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        if settings.environment == "development":
            detail = str(exc)
        else:
            detail = "An unexpected error occurred."
        return JSONResponse(status_code=500, content={"detail": detail})

    return app


app = create_app()
