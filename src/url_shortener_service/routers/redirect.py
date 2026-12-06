import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from src.url_shortener_service.database import get_db
from src.url_shortener_service.redis_client import get_redis
from src.url_shortener_service.services.url_services import (
    UrlShortenerService,
    get_url_service,
)
from src.url_shortener_service.tasks import track_click_task

logger = logging.getLogger("url_shortener")

router = APIRouter()


@router.get("/{short_code}")
async def access_url(
    request: Request,
    short_code: str,
    service: UrlShortenerService = Depends(get_url_service),
    db: AsyncSession = Depends(get_db),
    redis: Redis = Depends(get_redis),
):
    resolved = await service.resolve_url(short_code, db, redis)
    if resolved is None:
        raise HTTPException(
            status_code=404, detail="Short code or custom alias not found"
        )
    url_id, original_url = resolved

    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")
    referrer = request.headers.get("referer")

    try:
        track_click_task.delay(url_id, ip_address, user_agent, referrer)
    except Exception:  # noqa: BLE001
        logger.warning("could not enqueue click", extra={"url_id": url_id})

    return RedirectResponse(url=original_url)
