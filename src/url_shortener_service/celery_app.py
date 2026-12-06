from celery import Celery
from celery.schedules import crontab

from src.url_shortener_service.settings import settings

celery_app = Celery(
    "url_shortener",
    broker=settings.redis_url,
    include=["src.url_shortener_service.tasks"],
)

celery_app.conf.task_publish_retry = False
celery_app.conf.broker_transport_options = {
    "socket_connect_timeout": 1,
    "socket_timeout": 1,
}

celery_app.conf.timezone = "UTC"
celery_app.conf.beat_schedule = {
    "deactivate-expired-urls-nightly": {
        "task": "src.url_shortener_service.tasks.deactivate_expired_urls_task",
        "schedule": crontab(hour=0, minute=0),
    },
}
