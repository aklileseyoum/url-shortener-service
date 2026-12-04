from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.url_shortener_service.database import get_db
from src.url_shortener_service.redis_client import get_redis

router = APIRouter(tags=["health"])


async def check_dependencies(db: AsyncSession, redis: Redis) -> JSONResponse:
    checks: dict[str, str] = {}
    try:
        await db.execute(select(1))
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001
        checks["database"] = "unavailable"
    try:
        await redis.ping()
        checks["redis"] = "ok"
    except Exception:  # noqa: BLE001
        checks["redis"] = "unavailable"

    healthy = all(status == "ok" for status in checks.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "healthy" if healthy else "unhealthy", "checks": checks},
    )


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "alive"}


@router.get("/health")
async def health(
    db: AsyncSession = Depends(get_db), redis: Redis = Depends(get_redis)
) -> JSONResponse:
    return await check_dependencies(db, redis)


@router.get("/ready")
async def ready(
    db: AsyncSession = Depends(get_db), redis: Redis = Depends(get_redis)
) -> JSONResponse:
    return await check_dependencies(db, redis)
