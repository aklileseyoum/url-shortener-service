import asyncio

from celery.utils.log import get_task_logger
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.url_shortener_service.celery_app import celery_app
from src.url_shortener_service.database import DATABASE_URL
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
