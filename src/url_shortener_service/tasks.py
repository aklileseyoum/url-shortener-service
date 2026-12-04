import asyncio
from datetime import UTC, datetime

from celery.utils.log import get_task_logger
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.url_shortener_service.celery_app import celery_app
from src.url_shortener_service.database import DATABASE_URL
from src.url_shortener_service.models import URL
from src.url_shortener_service.services.url_services import UrlShortenerService

logger = get_task_logger(__name__)

# The worker's own engine. NullPool = no kept connections: each task opens
# its own and closes it, because every asyncio.run() is a new event loop.
worker_engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
WorkerSession = async_sessionmaker(worker_engine, expire_on_commit=False)


async def _track_click(
    url_id: int, ip_address: str | None, user_agent: str | None, referrer: str | None
) -> None:
    async with WorkerSession() as db:
        await UrlShortenerService().record_click(
            url_id, db, ip_address, user_agent, referrer
        )


@celery_app.task
def track_click_task(
    url_id: int, ip_address: str | None, user_agent: str | None, referrer: str | None
) -> None:
    asyncio.run(_track_click(url_id, ip_address, user_agent, referrer))
    logger.info("Recorded click for url_id=%s", url_id)


async def _deactivate_expired_urls() -> int:
    now = datetime.now(UTC).replace(tzinfo=None)
    async with WorkerSession() as db:
        result = await db.execute(
            update(URL)
            .where(
                URL.is_active.is_(True),
                URL.expires_at.is_not(None),
                URL.expires_at < now,
            )
            .values(is_active=False)
            .returning(URL.id)
        )
        deactivated_ids = result.scalars().all()
        await db.commit()
        return len(deactivated_ids)


@celery_app.task
def deactivate_expired_urls_task() -> None:
    count = asyncio.run(_deactivate_expired_urls())
    logger.info("Deactivated %s expired URLs", count)
