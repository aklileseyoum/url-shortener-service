from celery import Celery

from src.url_shortener_service.settings import settings

celery_app = Celery(
    "url_shortener",
    broker=settings.redis_url,
    include=["src.url_shortener_service.tasks"],
)
