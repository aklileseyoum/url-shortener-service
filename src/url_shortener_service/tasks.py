import asyncio
from datetime import UTC, datetime

import httpx
from celery.utils.log import get_task_logger
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.url_shortener_service.celery_app import celery_app
from src.url_shortener_service.database import DATABASE_URL
from src.url_shortener_service.models import URL
from src.url_shortener_service.services.url_services import UrlShortenerService
from src.url_shortener_service.settings import settings

logger = get_task_logger(__name__)

worker_engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
WorkerSession = async_sessionmaker(worker_engine, expire_on_commit=False)


class PreviewTemporaryError(Exception):
    """Failure that might succeed if we try again later."""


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


async def _fetch_preview(url_id: int) -> None:
    async with WorkerSession() as db:
        url = await db.get(URL, url_id)
        if url is None:
            logger.warning("URL %s not found, skipping preview", url_id)
            return

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(
                    f"{settings.preview_service_url}/preview",
                    json={"url": url.original_url},
                )
        except (httpx.TimeoutException, httpx.ConnectError) as e:
            raise PreviewTemporaryError(f"Preview service unreachable: {e}") from e

        if response.status_code == 400:
            logger.info("Preview rejected for url_id=%s: %s", url_id, response.text)
            return

        if response.status_code >= 500:
            raise PreviewTemporaryError(f"Preview failed with {response.status_code}")

        response.raise_for_status()
        data = response.json()

        url.title = data.get("title")
        url.description = data.get("description")
        url.favicon = data.get("favicon")
        await db.commit()


@celery_app.task(
    autoretry_for=(PreviewTemporaryError,),
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
    max_retries=3,
)
def fetch_preview_task(url_id: int) -> None:
    asyncio.run(_fetch_preview(url_id))
    logger.info("Fetched preview for url_id=%s", url_id)
