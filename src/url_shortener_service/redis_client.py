from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError


def get_redis(request: Request) -> Redis:
    return request.app.state.redis


async def invalidate_url_cache(redis: Redis, *codes: str | None) -> None:
    keys = [f"url:{code}" for code in codes if code]
    if not keys:
        return
    try:
        await redis.delete(*keys)
    except RedisError:
        pass
