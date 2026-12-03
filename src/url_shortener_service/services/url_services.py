import json
import secrets
import string
from collections.abc import Sequence
from datetime import UTC, datetime

import httpx
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from src.url_shortener_service.models import URL, Click

CACHE_TTL_SECONDS = 3600


class UrlShortenerService:

    async def save_to_db(
        self, user_id: int, url: str, db: AsyncSession, custom_alias: str | None = None
    ) -> URL:
        for _ in range(3):
            short_code = generate_code()

            if custom_alias:
                existing = (
                    await db.execute(
                        select(URL).where(
                            (URL.short_code == custom_alias)
                            | (URL.custom_alias == custom_alias)
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    raise ValueError("That alias is already taken")

            new_url = URL(
                original_url=url,
                short_code=short_code,
                custom_alias=custom_alias,
                owner_id=user_id,
            )

            db.add(new_url)
            try:
                await db.commit()
                await db.refresh(new_url)
                return new_url
            except IntegrityError:
                await db.rollback()

        raise ValueError("Could not generate a unique short code")

    async def update_url(
        self, user_id: int, short_code: str, new_original_url: str, db: AsyncSession
    ) -> URL:
        url = (
            await db.execute(
                select(URL).where(
                    (URL.short_code == short_code) | (URL.custom_alias == short_code)
                )
            )
        ).scalar_one_or_none()
        if url is None:
            raise ValueError("URL not found")
        if url.owner_id != user_id:
            raise PermissionError("Not your URL")

        url.original_url = new_original_url
        await db.commit()
        await db.refresh(url)
        return url

    async def delete_url(self, user_id: int, short_code: str, db: AsyncSession) -> URL:
        url = (
            await db.execute(
                select(URL)
                .where(
                    (URL.short_code == short_code) | (URL.custom_alias == short_code)
                )
                .options(selectinload(URL.tags))
            )
        ).scalar_one_or_none()

        if url is None:
            raise ValueError("URL not found")
        if url.owner_id != user_id:
            raise PermissionError("Not your URL")

        await db.delete(url)
        await db.commit()
        return url

    async def list_my_urls(self, user_id: int, db: AsyncSession) -> Sequence[URL]:
        result = await db.execute(
            select(URL).where(URL.owner_id == user_id).options(selectinload(URL.tags))
        )
        return result.scalars().all()

    async def get_url_details(
        self, user_id: int, short_code: str, db: AsyncSession
    ) -> URL:
        url = (
            await db.execute(
                select(URL)
                .where(
                    (URL.short_code == short_code) | (URL.custom_alias == short_code),
                    URL.owner_id == user_id,
                )
                .options(selectinload(URL.tags))
            )
        ).scalar_one_or_none()

        if url is None:
            raise ValueError("URL not found")
        return url

    async def resolve_url(
        self, short_code: str, db: AsyncSession, redis: Redis
    ) -> tuple[int, str] | None:
        key = f"url:{short_code}"

        try:
            cached = await redis.get(key)
        except RedisError:
            cached = None
        if cached is not None:
            data = json.loads(cached)
            return data["id"], data["original_url"]

        now = datetime.now(UTC).replace(tzinfo=None)
        url = (
            await db.execute(
                select(URL).where(
                    (URL.short_code == short_code) | (URL.custom_alias == short_code),
                    URL.is_active.is_(True),
                    URL.expires_at.is_(None) | (URL.expires_at > now),
                )
            )
        ).scalar_one_or_none()
        if url is None:
            return None

        ttl = CACHE_TTL_SECONDS
        if url.expires_at is not None:
            ttl = min(ttl, int((url.expires_at - now).total_seconds()))
        if ttl > 0:
            try:
                await redis.set(
                    key,
                    json.dumps({"id": url.id, "original_url": url.original_url}),
                    ex=ttl,
                )
            except RedisError:
                pass
        return url.id, url.original_url

    async def record_click(
        self,
        url_id: int,
        db: AsyncSession,
        ip_address: str | None,
        user_agent: str | None,
        referrer: str | None,
    ) -> None:
        location = (
            await get_location_from_ip(ip_address)
            if ip_address
            else {"country": None, "city": None}
        )
        db.add(
            Click(
                url_id=url_id,
                ip_address=ip_address,
                user_agent=user_agent,
                referrer=referrer,
                country=location["country"],
                city=location["city"],
            )
        )
        await db.execute(
            update(URL).where(URL.id == url_id).values(click_count=URL.click_count + 1)
        )
        await db.commit()

    # async def record_click(
    #     self, short_code: str, db: AsyncSession, ip_address: str | None
    # ) -> str | None:
    #     url = (
    #         await db.execute(
    #             select(URL).where(
    #                 (URL.short_code == short_code) | (URL.custom_alias == short_code)
    #             )
    #         )
    #     ).scalar_one_or_none()
    #     if url is None:
    #         return None

    #     location = (
    #         await get_location_from_ip(ip_address)
    #         if ip_address
    #         else {"country": None, "city": None}
    #     )
    #     url.click_count += 1
    #     click = Click(url_id=url.id, country=location["country"], city=location["city"])
    #     db.add(click)
    #     await db.commit()
    #     return url.original_url


def generate_code():
    alphabet = string.ascii_uppercase + string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(6))


async def get_location_from_ip(ip_address: str) -> dict[str, str | None]:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(f"http://ip-api.com/json/{ip_address}")
        data = response.json()
        return {"country": data.get("country"), "city": data.get("city")}
    except Exception:  # noqa: BLE001
        return {"country": None, "city": None}


def get_url_service() -> UrlShortenerService:
    return UrlShortenerService()
